"""sources/capture.py — 采集源：ffmpeg rawvideo → numpy 帧。

三种入口（屏幕 / OBS / 文件回放）归结成同一个迭代器：
    yield (frame HxWx3 uint8, seq, t_rel)

两个硬约束（都是踩出来的）：
  - 一次 spawn、常驻读管道；逐帧 spawn 实测 135ms，10fps 根本撑不住
  - 子进程必须走 runtime/spawn（不带 CREATE_NO_WINDOW 就会弹黑框）
"""

from __future__ import annotations

import threading
from collections import deque

import numpy as np

from ..paths import ffmpeg_path
from ..runtime import spawn


def _desktop_args(w: int, h: int, fps: int, engine: str) -> list[str]:
    if engine == "ddagrab":
        return ["-f", "lavfi", "-i", f"ddagrab=output_idx=0:framerate={fps}",
                "-vf", f"hwdownload,format=bgra,scale={w}:{h}:flags=area"]
    return ["-f", "gdigrab", "-framerate", str(fps), "-i", "desktop",
            "-vf", f"scale={w}:{h}:flags=area"]


def probe_ddagrab() -> dict:
    """试抓一帧判断 ddagrab 可用性。任何失败都返回 {ok:False}，不抛。"""
    try:
        p = spawn.run([ffmpeg_path(), "-hide_banner", "-loglevel", "error",
                       "-f", "lavfi", "-i", "ddagrab=output_idx=0:framerate=1",
                       "-frames:v", "1", "-vf", "hwdownload,format=bgra",
                       "-f", "null", "-"], timeout=8)
        return {"ok": p.returncode == 0, "error": p.stderr.decode(errors="replace")[-300:]}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


class CaptureSource:
    """一个常驻 ffmpeg 管道（或文件读取器）。frames() 是迭代器，stop() 收尾。"""

    def __init__(self, w: int, h: int, fps: int, source: str = "desktop",
                 file_path: str = "", engine: str = "gdigrab", srt_port=18930, srt_secret=""):
        self._secret = srt_secret if source == "srt" else ""
        self.w, self.h, self.fps = w, h, fps
        self.engine = engine if source == "desktop" else source
        self.frame_bytes = w * h * 3

        self._proc = None
        self._fd = None
        self._stderr_tail: deque[str] = deque(maxlen=20)
        self._stderr_reader: threading.Thread | None = None
        self._stopped = False
        self._file = None
        self.frame_count = 0

        if source == "file":
            from pathlib import Path
            self._file = Path(file_path)
            if not self._file.exists():
                raise FileNotFoundError(f"文件不存在：{file_path}")
            self.frame_count = self._file.stat().st_size // self.frame_bytes
            if self.frame_count <= 0:
                raise RuntimeError(f"文件太小或分辨率不匹配（需要 {w}×{h} 的 rawvideo）")
        else:
            args = [ffmpeg_path(), "-hide_banner", "-loglevel", "error"]
            if source == "srt":
                import re
                if srt_secret and not re.fullmatch(r'[a-zA-Z0-9_-]{10,79}', srt_secret):
                    raise ValueError("SRT 密码请使用 10–79 位字母、数字、下划线或短横线")
                url = f"srt://0.0.0.0:{int(srt_port)}?mode=listener&latency=150000"
                if srt_secret:
                    url += f"&passphrase={srt_secret}&pbkeylen=16"
                args += ["-f", "mpegts", "-analyzeduration", "500000", "-probesize", "524288",
                         "-i", url, "-an", "-sn", "-vf", f"fps={fps},scale={w}:{h}:flags=area"]
            elif source == "obs":
                args += ["-f", "dshow", "-i", "video=OBS Virtual Camera",
                         "-vf", f"fps={fps},scale={w}:{h}:flags=area"]
            else:
                args += _desktop_args(w, h, fps, engine)
            args += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-fps_mode", "passthrough", "pipe:1"]
            self._proc = spawn.popen(args, bufsize=self.frame_bytes)
            # stderr 必须有人读：管道写满 ffmpeg 会卡死，表现为"画面不动但进程还活着"
            self._stderr_reader = threading.Thread(target=self._drain_stderr, daemon=True)
            self._stderr_reader.start()

    def _drain_stderr(self) -> None:
        try:
            for line in iter(self._proc.stderr.readline, b""):
                text = line.decode(errors="replace").strip()
                if text:
                    self._stderr_tail.append(text.replace(self._secret, "***") if self._secret else text)
        except Exception:
            pass

    # ---------- 帧 ----------

    def _read_file(self):
        if self._fd is None:
            self._fd = open(self._file, "rb")
        buf = self._fd.read(self.frame_bytes)
        if len(buf) < self.frame_bytes:
            return None
        return np.frombuffer(buf, dtype=np.uint8).reshape(self.h, self.w, 3)

    def _read_pipe(self):
        buf = self._proc.stdout.read(self.frame_bytes)
        if len(buf) < self.frame_bytes:
            return None       # stderr 由 _drain_stderr 线程负责，这里不要抢读
        return np.frombuffer(buf, dtype=np.uint8).reshape(self.h, self.w, 3)

    def frames(self):
        import time
        seq = 0
        t0 = time.monotonic()
        # 文件回放按 fps 走时钟：否则 20 帧几十毫秒放完，门控的 0.45s 合并窗口
        # 会把所有切镜并成一条，和真实使用完全不是一回事
        period = 1.0 / max(1, self.fps) if self._file is not None else 0.0
        while not self._stopped:
            if period:
                wait = t0 + seq * period - time.monotonic()
                if wait > 0:
                    time.sleep(min(wait, period))
            frame = self._read_file() if self._file else self._read_pipe()
            if frame is None:
                return
            yield frame, seq, time.monotonic() - t0
            seq += 1

    def stderr_tail(self) -> str:
        if self._stderr_reader:
            self._stderr_reader.join(timeout=0.25)
        return "\n".join(list(self._stderr_tail)[-5:])[-1200:]

    @property
    def source_is_file(self) -> bool:
        return self._file is not None

    def stop(self) -> None:
        self._stopped = True
        try:
            if self._proc and self._proc.poll() is None:
                self._proc.kill()
                self._proc.wait(timeout=2)
        except Exception:
            pass
        if self._proc and self._proc.poll() is not None:
            self._stderr_reader.join(timeout=0.25)
            self._proc.stdout.close()
            if not self._stderr_reader.is_alive():
                self._proc.stderr.close()
        try:
            if self._fd:
                self._fd.close()
        except Exception:
            pass
