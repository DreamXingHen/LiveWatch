"""Main window for configuration, live status, observation and history."""

from __future__ import annotations

from dataclasses import replace
import threading
import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QMenu, QSystemTrayIcon, QStyle,
    QListWidget, QListWidgetItem, QSplitter, QTabWidget, QMessageBox, QPlainTextEdit, QInputDialog,
)

from ..config import Settings, save_settings
from .. import desktop
from ..paths import ROOT
from .shortcuts import Shortcuts, HotkeyFilter
from .dashboard import STYLE, StatusCard, StoryboardPreview
from .rules import manage_rules, show_history
from .settings_panel import SOURCE_NAMES, SettingsPanel


def _label(text: str, role: str) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setProperty("role", role)
    return label


class MainWindow(QWidget):
    apply_finished = Signal(str, str)

    def __init__(self, settings: Settings, session, state, *, on_apply_settings=None):
        super().__init__()
        self.s = settings
        self.session = session
        self.state = state
        self.on_apply_settings = on_apply_settings or session.apply_settings
        self._last_seq = 0
        self._log_key = None
        self._preview_key = None
        self.tray = self.keys = None
        self.pending_privacy = False
        self._busy = False
        self._closing_setup = False
        self.apply_finished.connect(self._apply_done, Qt.QueuedConnection)

        self.setObjectName("liveWatch")
        self.setWindowTitle("LiveWatch 桌面助手")
        self.setWindowIcon(QIcon(str(ROOT / "assets" / "app.ico")))
        self.setStyleSheet(STYLE)
        self.setMinimumSize(780, 550)
        self.resize(self.s.window_w or 1180, self.s.window_h or 720)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 12, 18, 16)
        root.setSpacing(12)
        root.addLayout(self._header())
        statuses = QHBoxLayout()
        statuses.setSpacing(8)
        self.row_cap = StatusCard("画面采集")
        self.row_observer = StatusCard("故事板与观察")
        self.row_rec = StatusCard("录像归档")
        self.row_vlm = StatusCard("视频小模型")
        self.row_voice = StatusCard("语音唤醒")
        self.row_mcp = StatusCard("Agent 接口")
        for card in (self.row_cap, self.row_observer, self.row_rec, self.row_vlm, self.row_voice, self.row_mcp):
            statuses.addWidget(card, 1)
        root.addLayout(statuses)

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(12)
        split.setChildrenCollapsible(False)
        split.addWidget(self._settings())
        split.addWidget(self._workspace())
        split.setSizes([min(424, self.width() // 2 + 6), 700])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.start(700)
        self._refresh()

    def attach_desktop(self, instance):
        self.keys = Shortcuts(int(self.winId()))
        self.hotkey_filter = HotkeyFilter(self)
        try:
            self.keys.apply(self.s.shortcuts)
        except ValueError as exc:
            self.state.log(str(exc), "warn")
            self._reply(str(exc))
        self.instance = instance
        self.timer.timeout.connect(self._check_instance)
        if QSystemTrayIcon.isSystemTrayAvailable():
            icon = self.windowIcon()
            if icon.isNull():
                icon = self.style().standardIcon(QStyle.SP_ComputerIcon)
            self.tray = QSystemTrayIcon(icon, self)
            self.menu = QMenu(self)
            self.menu.addAction("显示面板", self.restore)
            self.privacy_action = self.menu.addAction("隐私暂停", self._privacy)
            self.menu.addAction("退出", self.close)
            self.tray.setContextMenu(self.menu)
            self.tray.activated.connect(self._tray_activated)
            self.tray.show()

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.restore()

    def _check_instance(self):
        if self.instance.requested():
            self.restore()

    def restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def to_tray(self):
        if self.tray:
            self.hide()
        else:
            self.showMinimized()

    def trigger_shortcut(self, action):
        if self.controls.dialog and action != 'privacy':
            return
        if action == 'privacy':
            self._privacy()
        else:
            getattr(self, 'btn_' + action).click()

    def _header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        mark = QLabel()
        mark.setPixmap(self.windowIcon().pixmap(36, 36))
        row.addWidget(mark)
        row.addWidget(_label("LiveWatch", "title"))
        row.addStretch(1)
        self.btn_pause = QPushButton("暂停观察")
        self.btn_pause.setToolTip("暂停判断、故事板更新和提示，录像继续")
        self.btn_pause.clicked.connect(self._toggle_pause)
        self.btn_capture = QPushButton("开始采集")
        self.btn_capture.setObjectName("captureControl")
        self.btn_capture.setToolTip("使用已保存的采集设置。停止采集时结束录像。")
        self.btn_capture.clicked.connect(self._toggle_capture)
        self.btn_test = QPushButton("测试事件")
        self.btn_test.setToolTip("生成一条测试事件，用于验证 Agent 是否读到事件")
        self.btn_test.clicked.connect(self._emit_test)
        self.btn_quit = QPushButton("退出")
        self.btn_quit.clicked.connect(self.close)
        self.btn_privacy = QPushButton("隐私暂停")
        self.btn_privacy.setToolTip("停止画面、录像、语音监听。恢复时沿用之前的状态。")
        self.btn_privacy.clicked.connect(self._privacy)
        self.btn_tray = QPushButton("托盘")
        self.btn_tray.clicked.connect(self.to_tray)
        for button in (self.btn_test, self.btn_privacy, self.btn_tray, self.btn_quit, self.btn_pause, self.btn_capture):
            row.addWidget(button)
        return row

    def _settings(self) -> QWidget:
        pane = QWidget()
        pane.setMinimumWidth(295)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        title = _label("功能设置", "section")
        title.setMinimumHeight(34)
        layout.addWidget(title)
        self.controls = SettingsPanel(self.s, on_voice_enrollment=self.session.set_voice_enrollment)
        self.controls.reset.clicked.connect(self._reset)
        layout.addWidget(self.controls, 1)
        self.apply_status = _label("", "muted")
        self.apply_status.setWordWrap(True)
        layout.addWidget(self.apply_status)
        self.btn_apply = QPushButton("保存并应用")
        self.btn_apply.setObjectName("applySettings")
        self.btn_apply.clicked.connect(self._apply)
        layout.addWidget(self.btn_apply)
        return pane

    def _workspace(self) -> QWidget:
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        heading = QHBoxLayout()
        heading.addWidget(_label("最新故事板", "section"))
        heading.addStretch(1)
        self.preview_detail = _label("", "muted")
        self.btn_recording = QPushButton()
        self.btn_voice = QPushButton()
        self.btn_recording.clicked.connect(self._toggle_recording)
        self.btn_voice.clicked.connect(self._toggle_voice)
        for button in (self.btn_recording, self.btn_voice):
            button.setToolTip("即时切换，启动偏好仍在设置中修改")
            heading.addWidget(button)
        heading.addWidget(self.preview_detail)
        layout.addLayout(heading)
        self.preview = StoryboardPreview()
        layout.addWidget(self.preview, 3)

        self.assistant_reply = _label("", "muted")
        self.assistant_reply.setTextFormat(Qt.PlainText)
        self.assistant_reply.setWordWrap(True)
        self.assistant_reply.hide()
        layout.addWidget(self.assistant_reply)
        self.observations = QTabWidget()
        self.list = QListWidget()
        self.list.setIconSize(QSize(75, 42))
        self.list.itemDoubleClicked.connect(self._view_event)
        self.observations.addTab(self.list, "观察记录")
        self.logbox = QPlainTextEdit()
        self.logbox.setReadOnly(True)
        self.logbox.setMaximumBlockCount(300)
        self.observations.addTab(self.logbox, "运行日志")
        layout.addWidget(self.observations, 2)

        if self.session.storage:
            actions = QHBoxLayout()
            for title, action in (("问 Agent…", self._ask), ("标记反馈", self._feedback),
                                  ("规则…", self._rules), ("历史…", self._history)):
                button = QPushButton(title)
                button.clicked.connect(action)
                actions.addWidget(button)
            layout.addLayout(actions)
        return pane

    def _refresh(self) -> None:
        snapshot = self.state.snapshot()
        cap, pl = snapshot["capture"], snapshot["pipeline"]
        rec, mcp, vlm = snapshot["recorder"], snapshot["mcp"], snapshot["vlm"]
        listening = self.session.listening and not self.session.private
        self.controls.voice_status.setText(
            snapshot["voice"]["detail"] if listening else "监听已停止"
        )
        self.controls.asr_status.setText(snapshot["voice"]["asr_detail"])
        voice = snapshot["voice"]
        level, title = {
            "listening": ("ok", "仅测试" if self.s.voice_test else "正在监听"),
            "starting": ("warn", "正在启动"),
            "waiting": ("warn", "等待音源"),
            "off": ("off", "等待采集"),
            "transcribing": ("ok", "转录中"),
            "delivery_error": ("bad", "投递失败"),
            "asr_error": ("bad", "转录失败"),
        }.get(voice["status"], ("bad", "监听异常"))
        if not listening:
            level, title = "off", "已关闭"
        self.row_voice.update_state(level, title, voice["detail"] if listening else title)
        source = SOURCE_NAMES[self.s.source]
        if cap["healthy"]:
            self.row_cap.update_state("ok", f"{source} · {cap['fps']:g} FPS",
                                      f"{cap['engine']} · {cap['width']} × {cap['height']} · {cap['frames']} 帧")
        elif cap["status"] == "error":
            self.row_cap.update_state("bad", f"{source} · 采集失败", cap["detail"])
        elif cap["status"] == "running":
            self.row_cap.update_state("warn", f"{source} · 等待新帧", cap["detail"])
        else:
            level = "off" if cap["status"] in ("off", "idle") else "warn"
            self.row_cap.update_state(level, cap["detail"])

        if not self.s.mcp_enabled:
            self.row_mcp.update_state("off", "MCP 已关闭")
        elif mcp["healthy"]:
            status = "等待调用" if mcp["idle_sec"] is None else f"共 {mcp['requests']} 次调用"
            self.row_mcp.update_state("ok", f"{mcp['port']} · {status}",
                                      f"http://127.0.0.1:{mcp['port']}/mcp")
        else:
            level = "bad" if mcp["status"] == "error" else "warn"
            self.row_mcp.update_state(level, "监听失败" if level == "bad" else "等待启动", mcp["detail"])

        if not self.session.recording_enabled:
            self.row_rec.update_state("off", "录像已关闭")
        elif cap["status"] == "idle" and rec["status"] == "off":
            self.row_rec.update_state("off", "等待开始采集")
        elif rec["status"] == "recording":
            gaps = rec.get("gaps", 0)
            progress = f"{rec['bytes'] / 1024**2:.1f} MiB"
            self.row_rec.update_state("warn" if gaps else "ok",
                                      f"录像中 · 中断 {gaps} 次" if gaps else f"录像中 · {progress}",
                                      f"{rec['detail']}\n{rec['path'] or ''}")
        else:
            level = {"error": "bad", "starting": "warn"}.get(rec["status"], "off")
            self.row_rec.update_state(level, "录像失败 · 查看日志" if level == "bad" else rec["detail"],
                                      rec["detail"])

        self._refresh_vlm(vlm)

        active = cap["status"] in ("starting", "running")
        paused = active and pl["paused"]
        if paused:
            self.row_observer.update_state("warn", "已暂停")
        elif cap["healthy"]:
            self.row_observer.update_state("ok", f"观察中 · {self.s.fps} FPS 上限")
        else:
            self.row_observer.update_state("off", "等候采集")
        self.btn_pause.setText("继续观察" if paused else "暂停观察")
        self.btn_pause.setEnabled(not self._busy and active)
        self.btn_capture.setText("停止采集" if active else "开始采集")
        private = self.session.private
        ready = not self._busy and not self._closing_setup and not private
        self.btn_privacy.setText("解除隐私暂停" if private else "隐私暂停")
        self.btn_privacy.setEnabled(not self._closing_setup)
        self.btn_capture.setEnabled(ready)
        if rec["status"] == "error" and active:
            self.btn_recording.setText("重试录像")
        else:
            self.btn_recording.setText("停止录像" if self.session.recording_enabled and active else "开始录像")
        self.btn_recording.setEnabled(ready and active and self.s.source != 'file')
        failed = voice["status"] == "error"
        self.btn_voice.setText("重试监听" if listening and failed else "停止监听" if listening else "开始监听")
        self.btn_voice.setEnabled(ready and not self.controls.speech_setup.worker)
        self.controls.private = private or self.s.privacy
        self.controls.enroll.setEnabled(not self.controls.private)
        self.controls.profile_button.setEnabled(not self.controls.private and self.controls.voice_source.currentData() in ('device', 'tts_mic'))
        if private:
            self.row_cap.update_state("warn", "隐私暂停")
            self.row_voice.update_state("off", "监听已停")
        if self.tray:
            self.privacy_action.setText(self.btn_privacy.text())
            self.tray.setToolTip("LiveWatch · " + ("隐私暂停" if private else "正在运行"))
        self.btn_test.setEnabled(not self._busy and cap["healthy"])

        self._refresh_preview(cap, pl)
        self._refresh_events()
        self._refresh_logs()
        result = snapshot.get("agent_result")
        if result and result != getattr(self, "_last_agent_result", None):
            self._last_agent_result = result
            label = "Agent 已处理" if result["status"] == "done" else "Agent 处理失败"
            self._reply(f"{label} · {result['summary']}")

    def _refresh_vlm(self, vlm: dict) -> None:
        owner = "分流关闭"
        diagnostic = ""
        if not self.s.vlm_enabled:
            level, title = "off", "小模型已关闭"
        else:
            owner = {
                "bundled": "随附模型 · 由 LiveWatch 启停",
                "external": "现有服务 · 由服务端管理",
            }.get(vlm["service_source"], "正在确认服务来源")
            diagnostic = vlm["detail"]
            if vlm["status"] == "ready" and vlm["inference_status"] == "ok":
                level, title = "ok", f"推理正常 · {vlm['last_ms']} ms"
                diagnostic = "最近一次视觉推理成功"
            elif vlm["status"] == "ready" and vlm["inference_status"] == "error":
                level, title = "bad", "已连接 · 推理失败"
                diagnostic = vlm["inference_detail"]
            elif vlm["status"] == "ready":
                level, title = "warn", "已连接 · 正在验证推理"
            elif vlm["service_error"]:
                level, title = "bad", "随附模型启动失败"
                diagnostic = vlm["service_error"]
            else:
                level = "warn"
                title = {"unreachable": "服务未就绪", "connecting": "正在连接"}.get(vlm["status"], "等待启动")
        tooltip = "\n".join(part for part in (diagnostic, vlm["url"] if self.s.vlm_enabled else "") if part)
        self.row_vlm.update_state(level, title, tooltip)
        self.controls.vlm_status.setText(f"{title} · {diagnostic}" if diagnostic and level != "ok" else title)
        self.controls.vlm_status.setToolTip(tooltip)
        self.controls.vlm_owner.setText(owner)

    def _refresh_preview(self, cap: dict, pipeline: dict) -> None:
        mode = cap["status"]
        key = (self.session.pipeline, pipeline.get("stamps", 0), mode)
        if key != self._preview_key:
            self._preview_key = key
            jpeg = self.session.latest_storyboard() if mode in ("running", "finished") else b""
            message = "等待第一张故事板"
            if mode == "starting" and self.s.source == "srt":
                message = f"等待 OBS 推流 · SRT 端口 {self.s.srt_port}"
            if mode == "error":
                message = (cap["detail"].splitlines()[0] if self.s.source == "obs"
                           else "采集失败。请检查运行日志，再点击「开始采集」。")
            elif mode == "idle":
                message = "点击「开始采集」后显示故事板。"
            self.preview.set_image(jpeg, message)
        self.preview_detail.setText(
            f"{cap['width']} × {cap['height']}" if mode in ("running", "finished") else "")

    def _refresh_events(self) -> None:
        events = self.session.recent_events(40)
        if not events:
            return
        latest = events[-1]["seq"]
        if latest == self._last_seq:
            return
        self._last_seq = latest

        selected = self.list.currentItem()
        selected_id = selected.data(Qt.UserRole + 1) if selected else None
        self.list.clear()
        for rec in reversed(events[-40:]):
            item = QListWidgetItem()
            images = self.session.event_images(rec["seq"])
            if images:
                pm = QPixmap()
                if pm.loadFromData(images[0][1]):
                    item.setIcon(pm.scaledToHeight(56, Qt.SmoothTransformation))
            meta = (f"#{rec['seq']} {rec.get('label', '')} [{rec.get('urgency', '')}] "
                    f"sal={rec.get('salience')} score={rec.get('score')} "
                    f"t={rec.get('t_rel')}s cells={rec.get('cells')}")
            if rec.get("summary"):
                meta += f"\n  {rec['summary']}"
            item.setText(meta)
            item.setData(Qt.UserRole, rec["seq"])
            item.setData(Qt.UserRole + 1, rec.get("event_id"))
            item.setData(Qt.UserRole + 2, rec.get("process") or rec.get("source"))
            self.list.addItem(item)
            if selected_id and rec.get("event_id") == selected_id:
                self.list.setCurrentItem(item)
        for rec in reversed(events):
            if rec["seq"] <= getattr(self, "_last_reply_seq", 0):
                break
            if rec.get("reply"):
                self._last_reply_seq = rec["seq"]
                self._reply(rec["reply"])
                break

    def _refresh_logs(self) -> None:
        logs = self.state.logs(120)
        # 不能比 len：日志满 120 条后长度恒定，面板会永久冻结
        key = (len(self.state.logs(10000)), logs[-1][0] if logs else 0.0)
        if key == self._log_key:
            return
        self._log_key = key
        lines = [f"{time.strftime('%H:%M:%S', time.localtime(ts))} [{lvl[0].upper()}] {msg}"
                 for ts, lvl, msg in logs]
        scroll = self.logbox.verticalScrollBar()
        position = scroll.value()
        at_end = position == scroll.maximum()
        self.logbox.setPlainText("\n".join(lines))
        scroll.setValue(scroll.maximum() if at_end else position)

    def _reply(self, text: str) -> None:
        self.assistant_reply.setText(text)
        self.assistant_reply.show()

    def _toggle_recording(self):
        self._run_settings(self.session.toggle_recording, "正在切换录像…", "")

    def _toggle_voice(self):
        self._run_settings(self.session.toggle_voice, "正在切换监听…", "")

    def _toggle_pause(self) -> None:
        self.session.set_paused(not self.session.paused)
        self._refresh()

    def _toggle_capture(self) -> None:
        if self.state.snapshot()["capture"]["status"] in ("starting", "running"):
            self._run_settings(self.session.stop, "正在停止采集…", "")
        else:
            self._run_settings(self.session.start, "正在启动采集…", "")

    def _emit_test(self) -> None:
        result = self.session.emit_test_event()
        if result:
            self._reply(f"已生成测试事件 #{result['seq']}")
        self._refresh()

    def initialize(self, start) -> None:
        self._run_settings(start, "正在初始化…", "")

    def _privacy(self):
        if self._busy:
            if not self.session.private:
                self.pending_privacy = True
            return
        enabled = not self.session.private
        self.controls.private = enabled
        if enabled and self.controls.dialog:
            self.controls.dialog.cancel_for_privacy()
        self.s = replace(self.s, privacy=enabled)
        def change():
            self.session.set_private(enabled)
            save_settings(self.s)
        self._run_settings(change, "正在切换隐私状态…", "隐私暂停中" if enabled else "已恢复")

    def _reset(self):
        if self._busy or self.controls.speech_setup.worker:
            self.apply_status.setText("请等待当前操作结束")
            return
        if QMessageBox.question(self, "恢复默认设置",
                "重置偏好和快捷键？保留声纹、唤醒词、SRT 密码及已有文件。点击保存并应用后生效。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        defaults = Settings(voice_profile=self.s.voice_profile, voice_wake_word=self.s.voice_wake_word,
                            voice_wake_recordings=self.s.voice_wake_recordings, srt_secret=self.s.srt_secret)
        old = self.controls
        self.controls = SettingsPanel(defaults, on_voice_enrollment=self.session.set_voice_enrollment)
        self.controls.startup.setChecked(False)
        self.controls.reset.clicked.connect(self._reset)
        old.parentWidget().layout().replaceWidget(old, self.controls)
        old.hide()
        old.deleteLater()
        self._reset_pending = True
        self.apply_status.setText("已填入默认值，点击保存并应用生效")

    def _apply(self) -> None:
        if self._busy:
            return
        try:
            base = self.s
            if getattr(self, '_reset_pending', False):
                base = replace(Settings(), privacy=self.session.private)
            settings = self.controls.read(base)
            if self.keys:
                self.keys.apply(settings.shortcuts)
            previous = desktop.startup_enabled()
            try:
                desktop.set_startup(self.controls.startup.isChecked())
                save_settings(settings)
            except OSError:
                if self.keys:
                    self.keys.apply(self.s.shortcuts)
                desktop.set_startup(previous)
                raise
        except (ValueError, OSError) as exc:
            self.apply_status.setText(f"无法保存设置 · {exc}")
            return
        self._reset_pending = False
        self.s = settings
        self._run_settings(lambda: self.on_apply_settings(settings), "正在应用设置…", "设置已保存并应用")

    def _run_settings(self, change, pending: str, complete: str) -> None:
        if self._busy:
            return
        self._busy = True
        self.controls.setEnabled(False)
        self.btn_apply.setEnabled(False)
        self.btn_quit.setEnabled(False)
        self.apply_status.setText(pending)
        self._refresh()

        def work():
            error = ""
            try:
                change()
            except Exception as exc:
                error = f"操作失败 · {exc}"
                self.state.log(error, "error")
            self.apply_finished.emit(complete, error)

        threading.Thread(target=work, daemon=True, name="settings").start()

    def _apply_done(self, complete: str, error: str) -> None:
        self._busy = False
        self.controls.setEnabled(True)
        self.btn_apply.setEnabled(True)
        self.btn_quit.setEnabled(True)
        self.apply_status.setText(error or complete)
        self._refresh()
        if self.pending_privacy:
            self.pending_privacy = False
            if not self.session.private:
                self._privacy()

    def closeEvent(self, event) -> None:
        if self._busy or self.controls.dialog:
            event.ignore()
            return
        setup = self.controls.speech_setup
        if setup.worker:
            event.ignore()
            if not self._closing_setup and QMessageBox.question(
                    self, '准备语音环境', '语音环境正在准备，停止后退出 LiveWatch 吗？',
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                self._closing_setup = True
                self.btn_apply.setEnabled(False)
                self.btn_capture.setEnabled(False)
                if setup.worker:
                    setup.stopped.connect(self.close, Qt.QueuedConnection)
                    setup.cancel()
                else:
                    QTimer.singleShot(0, self.close)
            return
        try:
            save_settings(replace(self.s, window_w=self.width(), window_h=self.height()))
        except OSError as exc:
            self.state.log(f"窗口尺寸保存失败：{exc}", "warn")
        self.timer.stop()
        if self.keys:
            self.hotkey_filter.close()
            self.keys.apply({})
        if self.tray:
            self.tray.hide()
            from PySide6.QtWidgets import QApplication
            QApplication.quit()
        super().closeEvent(event)

    def _view_event(self, item) -> None:
        seq = item.data(Qt.UserRole)
        images = self.session.event_images(seq)
        if not images:
            QMessageBox.information(self, "故事板", "此事件的实时图片已移出缓存。可通过录像接口回查。")
            return
        dlg = QMessageBox(self)
        pm = QPixmap()
        pm.loadFromData(images[0][1])
        dlg.setIconPixmap(pm)
        dlg.setWindowTitle(f"事件 #{seq}")
        dlg.exec()

    def _feedback(self) -> None:
        selected = self.list.currentItem()
        event_id = selected.data(Qt.UserRole + 1) if selected else None
        if not event_id:
            QMessageBox.information(self, "反馈", "请先选中一条观察记录。")
            return
        choices = {"有用": "useful", "误报": "false_alarm", "应当提醒": "missed"}
        label, ok = QInputDialog.getItem(self, "反馈", "这次判断如何", list(choices), editable=False)
        if ok:
            self.session.storage.feedback(event_id, choices[label])
            self.state.log(f"已保存反馈：{label}")

    def _ask(self) -> None:
        question, ok = QInputDialog.getMultiLineText(self, "问 agent", "你想确认什么")
        if not ok or not question.strip():
            return
        try:
            self.session.ask(question)
        except (ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "提交问题失败", str(exc))
            return
        self._reply("已加入待办，等待 Agent 处理" if self.s.mcp_enabled
                    else "已加入待办 · MCP 当前关闭")

    def _rules(self) -> None:
        selected = self.list.currentItem()
        scope = selected.data(Qt.UserRole + 2) if selected else None
        manage_rules(self, self.session.storage, scope or "*")

    def _history(self) -> None:
        show_history(self, self.session.storage)
