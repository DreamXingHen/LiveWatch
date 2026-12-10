"""state.py — 软件对外可见的运行状态（UI 和 MCP 的 watch_status 都读这里）。

为什么单独抽出来：以前状态散在 app/pipeline/session 里，UI 只能看到"好像没反应"。
现在每个子系统（采集/MCP/冷备/小模型）都往这里报告自己的健康度，
UI 直接照着画，agent 也能从 watch_status 拿到同样的东西。

线程安全：所有读写都在锁内；log 用固定长度环形缓冲。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from pathlib import Path

LEVELS = ("info", "warn", "error")
MAX_LOG_BYTES = 5 * 1024 * 1024


class AppState:
    def __init__(self, log_size: int = 200, log_file: Path | None = None):
        self._lock = threading.Lock()
        self.started_at = time.time()
        self._log_file = log_file
        self._init_log_file()
        self.capture = dict(status="idle", detail="等待开始采集", width=0, height=0, fps=0,
                            frames=0, last_frame_ts=0.0, engine="")
        self.mcp = dict(status="stopped", detail="未启动", port=0, last_request_ts=0.0,
                        requests=0)
        self.recorder = dict(status="off", detail="未开启", path=None, bytes=0)
        self.vlm = dict(status="off", detail="未启用", url="", healthy=False,
                        inference_status="idle", inference_detail="", last_ms=None,
                        service_source="off", service_error="")
        self.voice = dict(status="off", detail="等待采集", asr_status="idle",
                          asr_detail="未加载 · 首次语音提问时加载", asr_resident=False)
        self.pipeline = dict(events=0, frames=0, gate_ms=0.0, stamp_ms=0.0, png_ms=0.0,
                             paused=False)
        self.agent_result = None
        self._log: deque[tuple[float, str, str]] = deque(maxlen=log_size)

    # ---------- 日志 ----------

    def _init_log_file(self) -> None:
        if not self._log_file:
            return
        try:
            self._log_file.parent.mkdir(parents=True, exist_ok=True)
            if self._log_file.exists() and self._log_file.stat().st_size > MAX_LOG_BYTES:
                self._log_file.replace(self._log_file.with_suffix(".log.1"))
        except Exception:
            self._log_file = None

    def log(self, msg: str, level: str = "info") -> None:
        if level not in LEVELS:
            level = "info"
        ts = time.time()
        with self._lock:
            self._log.append((ts, level, msg))
        if self._log_file:
            try:
                with open(self._log_file, "a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts))} "
                            f"[{level.upper()}] {msg}\n")
            except Exception:
                pass

    def logs(self, n: int = 100) -> list[tuple[float, str, str]]:
        with self._lock:
            return list(self._log)[-n:]

    # ---------- 更新 ----------

    def set_capture(self, **kw) -> None:
        with self._lock:
            self.capture.update(kw)

    def set_mcp(self, **kw) -> None:
        with self._lock:
            self.mcp.update(kw)

    def set_recorder(self, **kw) -> None:
        with self._lock:
            self.recorder.update(kw)

    def set_vlm(self, **kw) -> None:
        with self._lock:
            self.vlm.update(kw)

    def set_voice(self, status: str, detail: str) -> None:
        with self._lock:
            self.voice.update(status=status, detail=detail)

    def set_voice_asr(self, status: str, detail: str, resident: bool) -> None:
        with self._lock:
            self.voice.update(asr_status=status, asr_detail=detail, asr_resident=resident)

    def set_pipeline(self, **kw) -> None:
        with self._lock:
            self.pipeline.update(kw)

    def set_agent_result(self, task_id: str, status: str, summary: str) -> None:
        with self._lock:
            self.agent_result = dict(task_id=task_id, status=status, summary=summary)

    def touch_mcp_request(self) -> None:
        with self._lock:
            self.mcp["last_request_ts"] = time.time()
            self.mcp["requests"] = int(self.mcp.get("requests", 0)) + 1

    # ---------- 读 ----------

    def snapshot(self) -> dict:
        with self._lock:
            now = time.time()
            cap = dict(self.capture)
            age = (now - cap["last_frame_ts"]) if cap["last_frame_ts"] else None
            cap["frame_age_sec"] = round(age, 1) if age is not None else None
            # 判"真的在收帧"：运行中但 3 秒没有新帧 = 视觉上就是死的
            cap["healthy"] = (cap["status"] == "running" and age is not None and age < 3.0)
            mcp = dict(self.mcp)
            mcp["healthy"] = mcp["status"] == "listening"
            mcp["idle_sec"] = (round(now - mcp["last_request_ts"], 1)
                               if mcp["last_request_ts"] else None)
            return dict(
                uptime_sec=round(now - self.started_at),
                capture=cap,
                mcp=mcp,
                recorder=dict(self.recorder),
                vlm=dict(self.vlm),
                voice=dict(self.voice),
                pipeline=dict(self.pipeline),
                agent_result=dict(self.agent_result) if self.agent_result else None,
            )
