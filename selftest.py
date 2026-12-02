"""selftest.py — 端到端自检，不需要 ffmpeg / 显示器 / 模型。

覆盖：
  1. 子进程出口带 CREATE_NO_WINDOW（黑框 bug 的回归测试）
  2. Session 生命周期：文件源 → 采集 → 门控 → 事件（带故事板+证据图）
  3. 运行中热重启：改格数不用退出软件，且事件队列跨重启保留
  4. MCP 协议：initialize / tools/list / watch_events + 图片块
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import time
import urllib.request

import numpy as np

from dsh_live_watch.config import Settings
from dsh_live_watch.core.pipeline import Pipeline
from dsh_live_watch.mcp.server import TOOL_DEFS, create_server
from dsh_live_watch.runtime import spawn
from dsh_live_watch.runtime.session import Session
from dsh_live_watch.runtime.state import AppState

PASS = FAIL = 0
_LINES: list[str] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    global PASS, FAIL
    line = ("PASS  " if ok else "FAIL  ") + name + (f"  {extra}" if extra else "")
    print(line)
    _LINES.append(line)
    if ok:
        PASS += 1
    else:
        FAIL += 1


def write_report(tail: str) -> None:
    """结果同时落盘：某些受限终端里 stdout 拿不到，读文件更可靠。"""
    try:
        from dsh_live_watch.paths import ROOT
        p = ROOT / "logs" / "selftest.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(_LINES + [tail]), encoding="utf-8")
    except Exception:
        pass


def make_raw(path: str, w: int = 1280, h: int = 720, seg_frames: int = 4) -> int:
    """五段纯色的 rawvideo 文件，切点正好 4 个。"""
    colors = [(0, 0, 0), (200, 30, 30), (240, 240, 240), (30, 60, 220), (30, 180, 90)]
    with open(path, "wb") as f:
        for c in colors:
            frame = np.full((h, w, 3), c, np.uint8).tobytes()
            for _ in range(seg_frames):
                f.write(frame)
    return len(colors) * seg_frames


def wait_for(pred, timeout: float = 6.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.05)
    return False


def main() -> int:
    # 1. 子进程出口
    check("spawn 带 CREATE_NO_WINDOW", spawn._flags() != 0, f"flags=0x{spawn._flags():X}")

    # 2/3. Session 生命周期 + 热重启
    from dsh_live_watch.paths import ROOT
    tmp = str(ROOT / "tmp")
    os.makedirs(tmp, exist_ok=True)
    raw = os.path.join(tmp, "selftest.raw")
    n = make_raw(raw)

    s = Settings(source="file", resolution="720p", fps=5, cells=8, port=8791,
                 cold_backup=False, file_path=raw)
    state = AppState()
    sess = Session(s, state)
    sess.start()

    ok = wait_for(lambda: state.snapshot()["capture"]["status"] in ("running", "finished"))
    check("采集启动", ok, state.snapshot()["capture"]["detail"])

    ok = wait_for(lambda: state.snapshot()["pipeline"]["events"] >= 4)
    snap = state.snapshot()
    check("门控切镜 4/4", snap["pipeline"]["events"] == 4, f"events={snap['pipeline']['events']}")

    # 文件回放会自己结束；等它把最终帧数落进状态再断言
    wait_for(lambda: state.snapshot()["capture"]["status"] == "finished")
    snap = state.snapshot()
    check("采集到全部帧", snap["capture"]["frames"] == 20, f"frames={snap['capture']['frames']}")

    ev = sess.events.recent(1)
    imgs = sess.events.images(ev[0]["seq"]) if ev else []
    check("事件带故事板+证据图", len(imgs) >= 2,
          f"{len(imgs)} 张（{'/'.join(l for l, _ in imgs)}）")
    check("图片是 JPEG", bool(imgs) and imgs[0][1][:2] == b"\xff\xd8")
    # UI 和 MCP 读的是同一个事件缓存。
    cached = sess.event_images(ev[0]["seq"]) if ev else []
    check("UI 缩略图数据存在", bool(cached), f"{len(cached)} 张")

    # 手动测试事件：验证"事件 → MCP → agent"这条链（不依赖屏幕真的变化）
    trec = sess.emit_test_event()
    check("手动测试事件带图", bool(trec) and len(sess.events.images(trec["seq"])) >= 1,
          f"#{trec['seq']}" if trec else "")

    seq_before = sess.events.seq
    layout_before = sess.pipeline.layout()
    s2 = Settings(source="file", resolution="720p", fps=5, cells=12, port=8791,
                  cold_backup=False, file_path=raw)
    sess.restart(s2)
    out = wait_for(lambda: sess.pipeline is not None and sess.pipeline.layout()["rows"] == 3)
    layout_after = sess.pipeline.layout()
    check("热重启改格数（不退出软件）", out and layout_after["cols"] * layout_after["rows"] == 12,
          f"{layout_before['cols']}×{layout_before['rows']} → {layout_after['cols']}×{layout_after['rows']}")
    check("事件队列跨重启保留", sess.events.seq >= seq_before,
          f"seq {seq_before} → {sess.events.seq}")
    sess.close()

    # 4. MCP 协议（端口用 0 让系统分配，避免和正在跑的软件抢 8791）
    srv = create_server("127.0.0.1", 0, sess.events, lambda: dict(name="selftest"),
                        lambda: b"", TOOL_DEFS)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    time.sleep(0.3)

    def post(b):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp",
                                     data=json.dumps(b).encode(),
                                     headers={"content-type": "application/json"},
                                     method="POST")
        return json.loads(urllib.request.urlopen(req, timeout=5).read())

    check("MCP initialize", "protocolVersion" in post(
        dict(jsonrpc="2.0", id=1, method="initialize", params=dict(protocolVersion="2025-06-18")))["result"])
    tools = post(dict(jsonrpc="2.0", id=2, method="tools/list"))["result"]["tools"]
    check("MCP tools/list", [t["name"] for t in tools] ==
          ["watch_status", "watch_events", "watch_frame"], ",".join(t["name"] for t in tools))

    evr = post(dict(jsonrpc="2.0", id=3, method="tools/call",
                    params=dict(name="watch_events", arguments=dict(sinceSeq=0, maxImages=2))))
    content = evr["result"]["content"]
    imgs_out = [x for x in content if x["type"] == "image"]
    check("MCP 返回事件", json.loads(content[0]["text"])["count"] >= 1)
    check("MCP 返回图片块", len(imgs_out) > 0,
          f"{len(base64.b64decode(imgs_out[0]['data']))//1024}KB" if imgs_out else "")
    srv.shutdown()

    print(f"\n{PASS} 通过 / {FAIL} 失败")
    write_report(f"\n{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
