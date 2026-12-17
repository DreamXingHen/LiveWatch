# -*- coding: utf-8 -*-
"""唤醒桥接：常驻进程，把 livewatch 的 `deep` 待办主动送给 agent。

数据流：

    livewatch(采集/路由) ──写 SQLite 待办──> watch_claim_task(long-poll)
                                              │
                                        本桥接进程
                                              │ ACP session/prompt（独立 session）
                                              ▼
                                          agent（带 watch_* 工具）
                                              │ session/update 流式回包
                                              ▼
                                    watch_complete_task 回写结论

为什么要常驻：ACP 的 session 活在 agent 进程里；每次冷启动都要重新握手 + 建会话，
延迟高且丢上下文。常驻一个桥接进程，才能做到"事件到 → 立刻叫醒"。

`/new`：调 `new_session()` 换一个干净 session（清空上下文），旧 session 关掉。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .acp import AcpClient, AcpError
from .mcp_client import McpError, McpHttpClient

_LOG_MAX = 200


class WakeBridge:
    """一条 ACP 长连接 + 一个待办领取循环 + 一个本地控制口。"""

    def __init__(self, *, agent_argv, mcp_url, cwd, control_port=8792,
                 worker_id="livewatch-bridge", max_per_hour=30, cooldown_sec=30.0,
                 breaker_failures=3, breaker_pause_sec=300.0, log_path=None,
                 vision_model=None):
        self.agent_argv = list(agent_argv)
        self.mcp_url = mcp_url
        self.cwd = str(cwd)
        self.control_port = int(control_port)
        self.worker_id = worker_id
        self.max_per_hour = int(max_per_hour)
        self.cooldown_sec = float(cooldown_sec)
        self.breaker_failures = int(breaker_failures)
        self.breaker_pause_sec = float(breaker_pause_sec)
        self.log_path = Path(log_path) if log_path else None
        # 视觉模型：ACP 默认路由没有图像能力，切到 acp-vision.patch.yml 里的 OpenRouter 路由。
        self.vision_model = vision_model

        self.acp: AcpClient | None = None
        self.mcp: McpHttpClient | None = None
        self.session_id: str | None = None
        self.agent_info: dict = {}

        self._stop = threading.Event()
        self._session_lock = threading.Lock()
        # ACP 每个 session 同时只允许一个 prompt 在飞：领取循环和控制口必须互斥。
        self._prompt_lock = threading.Lock()
        self._window: deque[float] = deque()      # 最近一小时的唤醒时刻
        self._last_by_kind: dict[str, float] = {}
        self._failures = 0
        self._paused_until = 0.0
        self._stats = {"woken": 0, "failed": 0, "skipped": 0, "last_reply": "", "last_event": ""}
        self._server: ThreadingHTTPServer | None = None
        self._threads: list[threading.Thread] = []

    # ---- 日志 ----

    def log(self, message):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [BRIDGE] {message}"
        print(line, flush=True)
        if self.log_path is None:
            return
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()
        except OSError:
            pass

    # ---- 生命周期 ----

    def start(self, mcp_wait_sec=60.0):
        # livewatch 可能比桥接晚就绪（例如一起开机自启），先等 MCP 端口起来。
        self.mcp = McpHttpClient(self.mcp_url)
        deadline = time.monotonic() + mcp_wait_sec
        while True:
            try:
                self.mcp.initialize()
                break
            except McpError as error:
                if time.monotonic() >= deadline:
                    raise
                self.log(f"等 livewatch MCP 就绪…（{error}）")
                time.sleep(2)
        self.log(f"MCP 已连接：{self.mcp.server_info.get('name')}")

        self.acp = AcpClient(self.agent_argv, log=self.log)
        info = self.acp.start()
        self.agent_info = info.get("agentInfo") or {}
        self.log(f"ACP 已连接：{self.agent_info}")

        self._open_session()

        control = threading.Thread(target=self._serve_control, name="wake-control", daemon=True)
        control.start()
        self._threads.append(control)

        claimer = threading.Thread(target=self._claim_loop, name="wake-claim", daemon=True)
        claimer.start()
        self._threads.append(claimer)
        self.log(f"桥接就绪：控制口 http://127.0.0.1:{self.control_port}")

    def stop(self):
        self._stop.set()
        if self._server is not None:
            try:
                self._server.shutdown()
            except Exception:
                pass
            try:
                self._server.server_close()
            except Exception:
                pass
        if self.acp is not None:
            self.acp.close()

    def _open_session(self):
        """建一个干净的独立 session（= `/new`）。"""
        servers = []
        if self.mcp_url:
            # headers 必须是 {name,value} 数组；缺省会导致 MCP 静默不挂载。
            servers.append({"type": "http", "name": "livewatch",
                            "url": self.mcp_url, "headers": []})
        response = self.acp.new_session(self.cwd, mcp_servers=servers)
        with self._session_lock:
            self.session_id = response.get("sessionId")
        self.log(f"新 session：{self.session_id}")
        if self.vision_model:
            try:
                self.acp.set_config_option(self.session_id, "model", self.vision_model)
                self.log(f"已切模型：{self.vision_model}")
            except AcpError as error:
                self.log(f"切模型失败（沿用默认路由）：{error}")
        return response

    def new_session(self):
        """`/new`：关旧开新，返回新 sessionId。"""
        old = self.session_id
        if old and self.acp is not None:
            try:
                self.acp.close_session(old, timeout=10)
            except AcpError:
                pass
        response = self._open_session()
        return {"sessionId": self.session_id, "previous": old,
                "configOptions": response.get("configOptions") or []}

    # ---- 闸门 ----

    def _allow(self, kind):
        now = time.monotonic()
        if now < self._paused_until:
            return False, "熔断中"
        while self._window and now - self._window[0] > 3600:
            self._window.popleft()
        if len(self._window) >= self.max_per_hour:
            return False, "超每小时上限"
        last = self._last_by_kind.get(kind, 0.0)
        if kind and kind != "question" and now - last < self.cooldown_sec:
            return False, "同类冷却中"
        return True, ""

    def _record_wake(self, kind):
        now = time.monotonic()
        self._window.append(now)
        if kind:
            self._last_by_kind[kind] = now

    # ---- 待办循环 ----

    def _claim_loop(self):
        while not self._stop.is_set():
            try:
                text, _ = self.mcp.call_tool("watch_claim_task",
                                             {"workerId": self.worker_id, "waitMs": 25000})
            except McpError as error:
                self.log(f"领取失败：{error}")
                time.sleep(5)
                continue
            if self._stop.is_set():
                return
            try:
                task = (json.loads(text) or {}).get("task")
            except json.JSONDecodeError:
                task = None
            if not task:
                continue
            self._handle_task(task)

    def _handle_task(self, task):
        event = task.get("event") or {}
        kind = event.get("kind") or event.get("summary") or ""
        ok, reason = self._allow(kind)
        if not ok:
            self._stats["skipped"] += 1
            self.log(f"跳过事件 {task.get('event_id')}：{reason}")
            # 跳过也要交还租约，否则要等 120s 过期。
            self._complete(task, "failed", f"skipped: {reason}")
            return

        prompt = self._build_prompt(task)
        self._record_wake(kind)
        self._stats["last_event"] = str(task.get("event_id") or "")
        reply = ""
        try:
            chunks = []
            with self._prompt_lock:
                result = self.acp.prompt(self.session_id, prompt,
                                         on_chunk=lambda piece: chunks.append(piece),
                                         timeout=180)
            reply = "".join(chunks).strip()
            self._stats["woken"] += 1
            self._stats["last_reply"] = reply[:500]
            self._failures = 0
            self.log(f"唤醒完成 {task.get('event_id')}：{reply[:80]}")
            self._complete(task, "done", reply or f"stop: {result.get('stopReason')}")
        except AcpError as error:
            self._failures += 1
            self._stats["failed"] += 1
            self.log(f"唤醒失败 {task.get('event_id')}：{error}")
            self._complete(task, "failed", f"唤醒失败：{error}")
            if self._failures >= self.breaker_failures:
                self._paused_until = time.monotonic() + self.breaker_pause_sec
                self._failures = 0
                self.log(f"连续失败触发熔断，暂停 {self.breaker_pause_sec:.0f}s")

    def _build_prompt(self, task):
        event = task.get("event") or {}
        event_id = task.get("event_id") or event.get("event_id") or ""
        if event.get("question"):
            context = ("这是纯语音问题，没有随附画面。" if event.get("source") == "voice" else
                       f"可用 watch_review 按事件 ID {event_id} 回查当时的画面。" if self.vision_model else
                       "当前会话不支持图片，请按已有信息回答。")
            return f"请简短回应用户的问题。{context}\n用户问题：{event['question']}"
        summary = event.get("summary") or event.get("reason") or "（无摘要）"
        note = event.get("note") or ""
        salience = event.get("salience", event.get("importance", "?"))
        at = event.get("at") or event.get("captured_at") or ""
        detail = f"{summary}（附注：{note}）" if note else summary
        if self.vision_model:
            head = ("你是 livewatch 的视觉参谋。画面由本地小模型持续观察；"
                    "你也有视觉能力，可以调用 watch_frame 看最新故事板、"
                    "或 watch_review(utcTime=...) 回查原生分辨率的那一帧来核实细节。\n\n")
            ability = "看完画面后，只回一句结论（不超过 40 字），不要解释过程。"
        else:
            head = ("你是 livewatch 的视觉参谋。画面由本地小模型持续观察，事件摘要如下；"
                    "你没有图像输入能力，不要尝试看图片或调用截图类工具。\n\n")
            ability = ("需要更多上下文时可以调用 watch_events 查看相邻事件的摘要，或 watch_status 看采集状态。\n"
                       "只回一句结论（不超过 40 字），不要解释过程。")
        return (
            head
            + f"事件 ID：{event_id}\n"
            + f"时间：{at}\n"
            + f"重要度：{salience}/10\n"
            + f"视觉摘要：{detail}\n\n"
            + ability
        )

    def _complete(self, task, status, summary):
        try:
            self.mcp.call_tool("watch_complete_task", {
                "taskId": task.get("task_id") or task.get("event_id"),
                "leaseToken": task.get("lease_token"),
                "status": status,
                "summary": (summary or "")[:3000],
            })
        except McpError as error:
            self.log(f"回写失败：{error}")

    # ---- 控制口 ----

    def status(self):
        now = time.monotonic()
        return {
            "ok": True,
            "sessionId": self.session_id,
            "agent": self.agent_info,
            "mcp": self.mcp_url,
            "controlPort": self.control_port,
            "stats": dict(self._stats),
            "paused": now < self._paused_until,
            "pausedForSec": max(0.0, round(self._paused_until - now, 1)),
            "hourWindow": len(self._window),
            "limits": {"maxPerHour": self.max_per_hour, "cooldownSec": self.cooldown_sec,
                       "breakerFailures": self.breaker_failures,
                       "breakerPauseSec": self.breaker_pause_sec},
        }

    def _serve_control(self):
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def _json(self, code, payload):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/status"):
                    self._json(200, bridge.status())
                else:
                    self._json(404, {"ok": False, "error": "not found"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8") or "{}")
                except json.JSONDecodeError:
                    payload = {}
                if self.path.startswith("/new"):
                    try:
                        self._json(200, dict(ok=True, **bridge.new_session()))
                    except AcpError as error:
                        self._json(500, {"ok": False, "error": str(error)})
                    return
                if self.path.startswith("/wake"):
                    text = (payload.get("text") or "").strip()
                    if not text:
                        self._json(400, {"ok": False, "error": "缺少 text"})
                        return
                    ok, reason = bridge._allow("")
                    if not ok:
                        self._json(429, {"ok": False, "error": reason})
                        return
                    # ACP 同一 session 只能有一个 prompt；等不到就直接说忙，别硬塞。
                    if not bridge._prompt_lock.acquire(timeout=90):
                        self._json(409, {"ok": False, "error": "busy: 另一个唤醒正在进行"})
                        return
                    bridge._record_wake("")
                    reply = []
                    try:
                        bridge.acp.prompt(bridge.session_id, text,
                                          on_chunk=lambda piece: reply.append(piece),
                                          timeout=180)
                        bridge._stats["woken"] += 1
                        bridge._stats["last_reply"] = "".join(reply)[:500]
                        self._json(200, {"ok": True, "reply": "".join(reply)})
                    except AcpError as error:
                        bridge._stats["failed"] += 1
                        self._json(500, {"ok": False, "error": str(error)})
                    finally:
                        bridge._prompt_lock.release()
                    return
                if self.path.startswith("/stop"):
                    self._json(200, {"ok": True})

                    def _shutdown():
                        bridge.stop()
                        time.sleep(0.3)
                        os._exit(0)

                    threading.Thread(target=_shutdown, daemon=True).start()
                    return
                self._json(404, {"ok": False, "error": "not found"})

        self._server = ThreadingHTTPServer(("127.0.0.1", self.control_port), Handler)
        self._server.serve_forever()


def default_agent_argv():
    override = os.environ.get("LW_ACP_AGENT", "").strip()
    if override:
        return override.split()
    found = shutil.which("dsh")
    if found:
        argv = [found, "acp"]
    else:
        desktop = Path(r"D:\DSH\resources\runtime\cli\bin\dsh.cmd")
        if not desktop.is_file():
            raise SystemExit("找不到 dsh；请设置 LW_ACP_AGENT")
        argv = [str(desktop), "acp"]
    # 视觉路由是「覆盖层」形式：不往用户家目录写任何东西，只用 --patch 加载项目内的文件。
    patch = Path(__file__).resolve().parent.parent.parent / "acp-vision.patch.yml"
    if patch.is_file():
        argv += ["--patch", str(patch)]
    return argv


def main(argv=None):
    root = Path(__file__).resolve().parent.parent.parent
    parser = argparse.ArgumentParser(prog="python -m dsh_live_watch.wake.bridge")
    parser.add_argument("--agent", default="", help="自定义 ACP agent 启动命令")
    parser.add_argument("--mcp", default="http://127.0.0.1:8791/mcp")
    parser.add_argument("--cwd", default=str(root))
    parser.add_argument("--port", type=int, default=8792, help="本地控制口")
    parser.add_argument("--max-per-hour", type=int, default=30)
    parser.add_argument("--cooldown", type=float, default=30.0)
    parser.add_argument("--log", default=str(root / "logs" / "wake.log"))
    parser.add_argument("--model", default=os.environ.get(
        "LW_ACP_MODEL", '["openrouter","~deepseek/deepseek-flash-latest"]'),
        help="ACP session 的模型取值；传空字符串则沿用 agent 默认")
    args = parser.parse_args(argv)

    bridge = WakeBridge(
        agent_argv=(args.agent.split() if args.agent.strip() else default_agent_argv()),
        mcp_url=args.mcp, cwd=args.cwd, control_port=args.port,
        max_per_hour=args.max_per_hour, cooldown_sec=args.cooldown,
        log_path=args.log, vision_model=(args.model.strip() or None),
    )
    bridge.start()
    bridge.log("按 Ctrl+C 结束")
    try:
        while not bridge._stop.wait(1):
            pass
    except KeyboardInterrupt:
        pass
    bridge.log("正在退出…")
    bridge.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
