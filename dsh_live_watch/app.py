"""app.py — 入口：装配 runtime/state + session + mcp + ui。

进程结构（单进程多线程）：
    Qt 主线程    UI
    capture     采集 → 门控 → 事件
    mcp         常驻 HTTP，agent 连上来
    assistant   小模型判断和任务发布

窗口启动时初始化服务，画面采集由用户手动开始。
"""

from __future__ import annotations

import sys
import threading

from PySide6.QtWidgets import QApplication

from . import __version__, desktop
from .config import load_settings
from .mcp.assistant_tools import AssistantTools
from .mcp.server import TOOL_DEFS, create_server
from .paths import ROOT
from .runtime import crash
from .runtime.local_model import LocalModel
from .runtime.session import Session
from .runtime.state import AppState
from .runtime.storage import Storage
from .ui.main_window import MainWindow


class App:
    def __init__(self, settings):
        self.s = settings
        self.state = AppState(log_file=ROOT / "logs" / "watch.log")
        self.storage = Storage(ROOT / "data" / "assistant.sqlite3")
        self.session = Session(settings, self.state, storage=self.storage)
        self.local_model = LocalModel(self.state)
        self._monitor_stop = threading.Event()
        self.server = None
        self._mcp_thread = None
        self._mcp_lock = threading.RLock()
        self._closed = False

    def start(self) -> None:
        self.start_mcp()
        self.local_model.apply(self.s.vlm_enabled, self.s.vlm_url)
        self.session.apply_vlm()
        self.session.start_independent_voice()
        threading.Thread(target=self._monitor_model, name="model-health", daemon=True).start()

    def _monitor_model(self) -> None:
        while not self._monitor_stop.is_set():
            self.session.refresh_vlm_health()
            self._monitor_stop.wait(2)

    def apply_settings(self, settings) -> None:
        old_port = self.s.port
        self.s = settings
        if self.server is None or old_port != settings.port or not settings.mcp_enabled:
            self.restart_mcp()
        self.session.apply_settings(settings)
        self.local_model.apply(settings.vlm_enabled, settings.vlm_url)

    # ---------- MCP ----------

    def start_mcp(self) -> None:
        if not self.s.mcp_enabled:
            self.state.set_mcp(status="off", detail="MCP 已关闭", port=self.s.port)
            return

        def describe():
            snap = self.state.snapshot()
            pipeline = self.session.pipeline
            lay = pipeline.layout() if self.session.source and pipeline else {}
            return dict(
                name="dsh-live-watch", version=__version__,
                running=True, pid=__import__("os").getpid(),
                uptime_sec=snap["uptime_sec"],
                source=self.s.source, capture=snap["capture"],
                layout=lay, stats=snap["pipeline"],
                events=dict(total=self.session.events.seq, buffered=self.session.events.count),
                recorder=snap["recorder"], vlm=snap["vlm"], voice=snap["voice"],
            )

        try:
            self.server = create_server(
                "127.0.0.1", self.s.port, self.session.events, describe,
                latest_image=self.session.latest_storyboard,
                tool_defs=TOOL_DEFS,
                guard=lambda: self.s.mcp_enabled,
                on_request=self.state.touch_mcp_request,
                assistant_tools=AssistantTools(self.storage, self.session.events, self.session.review,
                                               enabled=lambda: self.s.mcp_enabled and not self._closed,
                                               on_result=self.state.set_agent_result),
            )
        except OSError as e:
            self.state.set_mcp(status="error", detail=f"端口 {self.s.port} 绑定失败：{e}",
                               port=self.s.port)
            self.state.log(f"MCP 端口绑定失败：{e}", "error")
            return

        self._mcp_thread = threading.Thread(target=self.server.serve_forever,
                                            name="mcp", daemon=True)
        self._mcp_thread.start()
        self.state.set_mcp(status="listening", detail="监听中", port=self.s.port, last_request_ts=0, requests=0)
        self.state.log(f"MCP 监听 http://127.0.0.1:{self.s.port}/mcp")

    def restart_mcp(self) -> None:
        with self._mcp_lock:
            if self._closed:
                return
            self.stop_mcp()
            self.start_mcp()

    def stop_mcp(self) -> None:
        if self.server:
            try:
                # 先确认 serve_forever 真的在跑：没跑时 shutdown() 会永久阻塞
                if self._mcp_thread and self._mcp_thread.is_alive():
                    self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass
            self.server = None
            self._mcp_thread = None
        self.state.set_mcp(status="stopped", detail="已停止")

    # ---------- 生命周期 ----------

    def shutdown(self) -> None:
        with self._mcp_lock:
            if self._closed:
                return
            self._closed = True
            self.state.log("正在退出…")
            self.stop_mcp()
        self._monitor_stop.set()
        try:
            self.session.close()
        finally:
            self.local_model.stop()


def main() -> int:
    crash.install()
    instance = desktop.Instance()
    if not instance.primary:
        return 0
    try:
        return _run(instance)
    finally:
        instance.close()


def _run(instance):
    warnings = []
    settings = load_settings(warnings.append)
    app = QApplication(sys.argv)
    live = App(settings)

    live.state.log(f"dsh-live-watch {__version__} 启动")
    live.state.log(f"参数：{settings.source} / {settings.resolution} / {settings.fps}fps / "
                   f"{settings.cells} 格 / MCP {settings.port}")

    win = MainWindow(settings, live.session, live.state, on_apply_settings=live.apply_settings)
    try:
        win.attach_desktop(instance)
        if settings.start_minimized and not warnings:
            win.to_tray()
        else:
            win.show()
        win.initialize(live.start)
        for message in warnings:
            live.state.log(message, 'warn')
            win._reply(message)
        return app.exec()
    finally:
        live.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
