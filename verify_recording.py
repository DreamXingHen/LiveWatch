"""verify_recording.py — 验收冷备：编码是不是 H.264、时长对不对、能不能回查出帧。

用法：python verify_recording.py [文件]     不带参数就用 recordings/ 里最新的那个
结果同时写 logs/recording.log（受限终端里 stdout 拿不到时读它）。
"""

from __future__ import annotations

import sys
from pathlib import Path

from dsh_live_watch.paths import ROOT, ffmpeg_path
from dsh_live_watch.runtime import spawn

LINES: list[str] = []


def log(s: str) -> None:
    print(s)
    LINES.append(s)


def newest() -> Path | None:
    d = ROOT / "recordings"
    files = sorted(d.glob("*.mp4")) + sorted(d.glob("*.mkv"))
    if not files:
        return None
    # 崩溃留下的碎片（<64KB）打不开，别拿它当"最新"来验收
    usable = [f for f in files if f.stat().st_size >= 65536]
    return max(usable or files, key=lambda p: p.stat().st_mtime)


def main() -> int:
    p = Path(sys.argv[1]) if len(sys.argv) > 1 else newest()
    if not p or not p.exists():
        log("没有找到录制文件（先打开软件录一会儿）")
        return 1

    log(f"文件: {p.name}")
    log(f"大小: {p.stat().st_size / 1048576:.2f} MB")

    # 旁挂 JSON 有我们自己记的时长（MKV 没正常收尾时 ffmpeg 读不到）
    side = p.with_suffix(".json")
    side_dur = None
    if side.exists():
        try:
            import json
            meta = json.loads(side.read_text(encoding="utf-8"))
            side_dur = meta.get("duration_sec")
            log(f"记录时长: {side_dur}s  ({meta.get('started_at')} → {meta.get('stopped_at')})")
        except Exception:
            pass

    probe = spawn.run([ffmpeg_path(), "-hide_banner", "-i", str(p)], timeout=30)
    text = probe.stderr.decode(errors="replace")
    codec_ok = False
    has_duration = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("Duration") or s.startswith("Stream #"):
            log("  " + s)
            if "Video: h264" in s:
                codec_ok = True
            if s.startswith("Duration") and "N/A" not in s:
                has_duration = True
    log(f"编码是 H.264: {'是' if codec_ok else '否'}")
    if not has_duration and side_dur is None:
        log("时长: 读不到（MKV 结束时未收尾，且没有旁挂 json）")

    # 回查：抽中段一帧，看耗时
    import time
    out = ROOT / "tmp" / "verify_frame.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    t0 = time.perf_counter()
    r = spawn.run([ffmpeg_path(), "-hide_banner", "-loglevel", "error",
                   "-ss", "2", "-i", str(p), "-frames:v", "1", "-y", str(out)], timeout=30)
    ms = (time.perf_counter() - t0) * 1000
    ok = r.returncode == 0 and out.exists() and out.stat().st_size > 1000
    log(f"回查 seek 2s: {'成功 ' + str(out.stat().st_size // 1024) + 'KB' if ok else '失败'}"
        f" / {ms:.0f}ms")

    report = ROOT / "logs" / "recording.log"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(LINES), encoding="utf-8")
    return 0 if (codec_ok and ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
