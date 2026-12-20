"""Editable settings in the main window. The app applies a single snapshot."""

from dataclasses import replace
import re
from pathlib import Path
from subprocess import TimeoutExpired

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout,
    QLabel, QMessageBox, QLineEdit, QPushButton, QScrollArea, QSpinBox, QStackedWidget, QTabWidget, QWidget,
)

from ..paths import ROOT
from .. import __version__, desktop
from .shortcuts import ACTIONS
from ..requirements_status import MODELS, issues, speech_issues
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from ..config import RESOLUTIONS, Settings, parse_voice_wake_words
from ..sources.voice import audio_applications, audio_devices
from ..sources.wake_words import keyword_tokens
from ..sources.vlm import Vlm
from .wake_recording import WakeRecordingDialog
from .speech_setup import SpeechSetup

SOURCE_NAMES = {"srt": "远端 OBS（SRT）", "desktop": "桌面", "obs": "OBS 虚拟摄像头", "file": "原始视频文件"}


class SettingsPanel(QTabWidget):
    def __init__(self, settings: Settings, on_voice_enrollment=None):
        super().__init__()
        self.on_voice_enrollment = on_voice_enrollment
        self.dialog = None
        self.private = settings.privacy
        self.setObjectName("settingsTabs")
        self.source = QComboBox()
        for value, label in SOURCE_NAMES.items():
            self.source.addItem(label, value)
        self.source.setCurrentIndex(self.source.findData(settings.source))
        self.resolution = QComboBox()
        for key, (width, height) in RESOLUTIONS.items():
            self.resolution.addItem(f"{key}   {width} × {height}", key)
        self.resolution.setCurrentIndex(self.resolution.findData(settings.resolution))
        self.fps = self._spin(settings.fps, 1, 30, " FPS")
        self.cells = self._spin(settings.cells, 2, 20)
        self.sheet_width = self._spin(settings.sheet_width, 600, 4000, " px")
        self.heartbeat = QDoubleSpinBox()
        self.heartbeat.setRange(0.5, 600)
        self.heartbeat.setSingleStep(0.5)
        self.heartbeat.setSuffix(" 秒")
        self.heartbeat.setValue(settings.heartbeat_sec)
        self.file = QLineEdit(settings.file_path)
        self.file.setPlaceholderText("RGB24 原始视频")
        self.file_row = self._picker(self.file, self._pick_file)
        self.source_hint = self._note("")
        self.source_hint.setTextFormat(Qt.PlainText)
        self.source_hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        capture = self._tab("采集")
        capture.addRow("画面来源", self.source)
        capture.addRow(self.source_hint)
        self.capture_form = capture
        self.srt_port = self._spin(settings.srt_port, 1024, 65535)
        self.srt_secret = QLineEdit(settings.srt_secret)
        self.srt_secret.setEchoMode(QLineEdit.Password)
        self.srt_secret.setPlaceholderText('选填，10–79 位英文、数字、_ 或 -')
        capture.addRow('SRT 端口', self.srt_port)
        capture.addRow('SRT 密码', self.srt_secret)
        self.srt_port.valueChanged.connect(self._update_source)
        self.srt_secret.textChanged.connect(self._update_source)
        capture.addRow("回放文件", self.file_row)
        capture.addRow("画质", self.resolution)
        capture.addRow("观察帧率", self.fps)
        capture.addRow("故事板格数", self.cells)
        capture.addRow("故事板宽度", self.sheet_width)
        capture.addRow("定时更新", self.heartbeat)

        self.recording = QCheckBox("启用录像归档")
        self.recording.setChecked(settings.cold_backup)
        self.record_height = self._spin(settings.cold_backup_height, 120, 2160, " px")
        self.record_fps = self._spin(settings.cold_backup_fps, 1, 60, " FPS")
        self.retention = self._spin(settings.archive_retention_minutes, 5, 1440, " 分钟")
        self.directory = QLineEdit(settings.cold_backup_dir)
        self.directory.setPlaceholderText("默认使用项目下的 recordings")
        self.directory_row = self._picker(self.directory, self._pick_directory)
        recording = self._tab("录像")
        recording.addRow(self.recording)
        recording.addRow("录像高度", self.record_height)
        recording.addRow("录像帧率", self.record_fps)
        recording.addRow("录像目录", self.directory_row)
        recording.addRow("保留期限", self.retention)
        recording.addRow(self._note("录像以 H.264 / MKV 分段保存，可按事件和时间回查。暂停观察时录像继续。"))

        self.vlm = QCheckBox("启用视频小模型分流")
        self.vlm.setChecked(settings.vlm_enabled)
        self.url = QLineEdit(settings.vlm_url)
        self.model = QLineEdit(settings.vlm_model)
        self.wake = self._spin(settings.wake_interval_sec, 0, 86400, " 秒")
        self.wake.setSpecialValueText("自动")
        self.vlm_status = self._note("")
        self.vlm_owner = self._note("")
        vlm = self._tab("视频小模型")
        vlm.addRow(self.vlm)
        self.reaction = QComboBox()
        self.reaction.addItem('自动分流 · 重要画面交给 Agent', 'auto')
        self.reaction.addItem('本地陪伴 · 只有提问交给 Agent', 'local')
        self.reaction.addItem('安静 · 只回应提问', 'quiet')
        self.reaction.setCurrentIndex(self.reaction.findData(settings.reaction_mode))
        vlm.addRow('回应方式', self.reaction)
        self.mode_hint = self._note("")
        vlm.addRow(self.mode_hint)
        self.reaction.currentIndexChanged.connect(self._update_reaction)
        self.vlm.toggled.connect(self._update_reaction)
        self._update_reaction()
        vlm.addRow("运行状态", self.vlm_status)
        vlm.addRow("服务管理", self.vlm_owner)
        vlm.addRow("服务地址", self.url)
        vlm.addRow("模型标识", self.model)
        vlm.addRow("概览间隔", self.wake)
        vlm.addRow(self._note("默认地址无现有服务时，LiveWatch 自动启动随附模型。停止采集后模型仍运行，关闭分流或退出时会停止。"))

        self.mcp = QCheckBox("启用 Agent 接口（MCP）")
        self.mcp.setChecked(settings.mcp_enabled)
        self.port = self._spin(settings.port, 1024, 65535)
        self.endpoint = QLabel()
        self.endpoint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        mcp = self._tab("Agent")
        mcp.addRow(self.mcp)
        mcp.addRow("监听端口", self.port)
        mcp.addRow("接入地址", self.endpoint)
        mcp.addRow(self._note("在 Agent 宿主注册此地址。待办由接入的 Agent 领取和处理。"))
        mcp.addRow(self._note("语音来源、唤醒词、声纹和离线转录已移到「语音」页。回应方式在「视频小模型」页调整。"))
        speech = self._tab("语音")
        self.voice = QCheckBox("启用语音唤醒与中文离线转录")
        self.voice.setChecked(settings.voice_enabled)
        self.asr_resident = QCheckBox("转录模型常驻")
        self.asr_resident.setChecked(settings.voice_asr_resident)
        self.asr_resident.setToolTip("后台加载转录模型，停止采集时仍保留。唤醒后才转录。")
        self.asr_status = self._note("")
        self.voice_source = QComboBox()
        self.voice_source.addItem("录音设备（麦克风或虚拟线路）", "device")
        self.voice_source.addItem("软件播放的声音", "application")
        self.voice_source.addItem("所有系统播放声音", "system")
        self.voice_source.addItem("Personal-TTS · 远端麦克风", "tts_mic")
        self.voice_source.addItem("Personal-TTS · 远端播放声", "tts_playback")
        self.voice_source.setCurrentIndex(self.voice_source.findData(settings.voice_source))
        self.voice_device = self._voice_selector(settings.voice_device, "留空使用首个录音设备")
        self.voice_application = self._voice_selector(settings.voice_application, "选择正在运行的软件")
        self.voice_targets = QStackedWidget()
        self.voice_targets.addWidget(self.voice_device)
        self.voice_targets.addWidget(self.voice_application)
        self.voice_target = QWidget()
        target_layout = QHBoxLayout(self.voice_target)
        target_layout.setContentsMargins(0, 0, 0, 0)
        target_layout.addWidget(self.voice_targets, 1)
        refresh_voice = QPushButton("刷新列表")
        refresh_voice.clicked.connect(self._refresh_voice_targets)
        target_layout.addWidget(refresh_voice)
        self.voice_hint = self._note("")
        self.voice_wake_word = QLineEdit(settings.voice_wake_word)
        self.voice_wake_word.setPlaceholderText("例如 小助手/晓助手")
        self.wake_recordings = dict(settings.voice_wake_recordings)
        wake_row = QWidget()
        wake_layout = QHBoxLayout(wake_row)
        wake_layout.setContentsMargins(0, 0, 0, 0)
        wake_layout.addWidget(self.voice_wake_word, 1)
        self.enroll = enroll = QPushButton("录音登记…")
        enroll.clicked.connect(self._record_wake_word)
        wake_layout.addWidget(enroll)
        self.voice_status = self._note("")
        self.voice_status.setTextFormat(Qt.PlainText)
        speech.addRow(self.voice)
        speech.addRow(self.voice_status)
        speech.addRow("语音来源", self.voice_source)
        speech.addRow(self.voice_target)
        self.voice_form = speech
        speech.addRow(self.voice_hint)
        speech.addRow("唤醒词", wake_row)
        speech.addRow(self._note("多个唤醒词用 / 分隔。录音登记使用本机录音设备。"))
        self.profile = list(settings.voice_profile)
        self.verify = QCheckBox('只接收我的声音')
        self.verify.setChecked(settings.voice_verify)
        self.vad = QCheckBox('人声检测断句')
        self.vad.setChecked(settings.voice_vad)
        self._vad_preference = settings.voice_vad
        self.vad.toggled.connect(self._remember_vad)
        self.independent = QCheckBox('没有画面也监听')
        self.independent.setChecked(settings.voice_independent)
        self.test_voice = QCheckBox('仅测试语音，不投递给 Agent')
        self.test_voice.setChecked(settings.voice_test)
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(.1, .7)
        self.threshold.setSingleStep(.05)
        self.threshold.setValue(settings.voice_threshold)
        self.similarity = QDoubleSpinBox()
        self.similarity.setRange(.2, .9)
        self.similarity.setSingleStep(.05)
        self.similarity.setValue(settings.voice_similarity)
        self.profile_button = QPushButton('重新登记我的声音' if self.profile else '登记我的声音')
        self.profile_button.clicked.connect(self._enroll_speaker)
        clear = QPushButton('清除声纹')
        clear.clicked.connect(self._clear_speaker)
        row = QHBoxLayout()
        row.addWidget(self.profile_button)
        row.addWidget(clear)
        speech.addRow('文字唤醒阈值', self.threshold)
        speech.addRow(self._note('数值越低越灵敏，已录音登记的唤醒词不受此值影响。'))
        speech.addRow(self.test_voice)
        speech.addRow(self._note("测试时保存并启动监听，念唤醒词再提问，识别结果显示在本页上方。"))
        speech.addRow(self.independent)
        speech.addRow(self._note('启用无画面监听后，启动软件和停止采集后仍会监听。'))
        speech.addRow(self.asr_resident)
        speech.addRow('转录模型', self.asr_status)
        speech.addRow(self.vad)
        speech.addRow(self.verify)
        speech.addRow(row)
        speech.addRow('声纹阈值', self.similarity)
        self.speaker_hint = self._note('')
        speech.addRow(self.speaker_hint)
        components = self._tab("环境与模型")
        components.addRow(self._note("仅离线语音需要语音环境。采集、录像与视觉功能不需要 .venv。"))
        self.speech_setup = SpeechSetup()
        self.speech_setup.refreshed.connect(self._refresh_requirements)
        components.addRow(self.speech_setup)
        self.requirement_labels = {}
        for key in ("语音环境", *MODELS, "视觉引擎"):
            self.requirement_labels[key] = self._note("")
            components.addRow(key, self.requirement_labels[key])
        components.addRow(self._note("将模型 ZIP 解压到 models 后点击「重新检测」。唤醒和转录需要各自的模型。使用外部视觉服务时可忽略本地视觉提示。"))
        actions = QGridLayout()
        entries = (("重新检测", self._refresh_requirements),
                   ("打开模型目录", self._open_models),
                   ("Python 官网", lambda: QDesktopServices.openUrl(QUrl("https://www.python.org/downloads/windows/"))),
                   ("打开日志目录", self._open_logs))
        for index, (title, callback) in enumerate(entries):
            button = QPushButton(title)
            button.clicked.connect(callback)
            actions.addWidget(button, index // 2, index % 2)
        components.addRow(actions)
        self.env_tab = self.widget(self.count() - 1)
        general = self._tab("通用与关于")
        general.addRow(self._note(f"LiveWatch  {__version__}  ·  Apache-2.0"))
        self.startup = QCheckBox("登录 Windows 时启动")
        self.startup.setChecked(desktop.startup_enabled())
        self.minimized = QCheckBox("启动后收至托盘")
        self.minimized.setChecked(settings.start_minimized)
        general.addRow(self.startup)
        general.addRow(self.minimized)
        general.addRow(self._note("下列全局快捷键留空即禁用。主键用字母、数字或 F1–F11。"))
        self.shortcuts = {}
        for action, title in ACTIONS.items():
            edit = QLineEdit(settings.shortcuts.get(action, ''))
            edit.setPlaceholderText("例如 Ctrl+Alt+P")
            general.addRow(title, edit)
            self.shortcuts[action] = edit
        self.reset = QPushButton("恢复默认设置…")
        general.addRow(self.reset)
        self.voice_missing = self._note("")
        prepare = QPushButton("准备语音环境")
        prepare.clicked.connect(self._show_environment)
        speech.insertRow(1, prepare)
        self.vision_missing = self._note("")
        speech.insertRow(1, self.voice_missing)
        vlm.insertRow(1, self.vision_missing)
        self._refresh_requirements()
        self.clear_profile = clear
        self.verify.toggled.connect(self._update_speaker)
        self._update_speaker()
        self.source.currentIndexChanged.connect(self._update_source)
        self.port.valueChanged.connect(self._update_endpoint)
        self.voice_source.currentIndexChanged.connect(self._update_voice_source)
        self._update_source()
        self._update_endpoint()
        self._update_voice_source()

    def _show_environment(self):
        self.setCurrentWidget(self.env_tab)

    def _open_models(self):
        self._open_folder("models")

    def _open_logs(self):
        self._open_folder("logs")

    def _open_folder(self, name):
        path = ROOT / name
        try:
            path.mkdir(exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except OSError as exc:
            QMessageBox.warning(self, "打开目录", str(exc))

    def _refresh_requirements(self):
        problems = issues()
        self.speech_setup.refresh("语音环境" in problems)
        for key, label in self.requirement_labels.items():
            label.setText(problems.get(key, "已找到"))
        self.voice_missing.setText("；".join(speech_issues()) or "基础语音文件已找到")
        missing = [problems[k] for k in ("本地视觉", "视觉引擎") if k in problems]
        self.vision_missing.setText(("；".join(missing) + "。仍可连接外部服务。") if missing else "本地视觉文件已找到")

    def _tab(self, name: str) -> QFormLayout:
        content = QWidget()
        form = QFormLayout(content)
        form.setContentsMargins(16, 18, 16, 18)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setVerticalSpacing(11)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        area = QScrollArea()
        area.setFrameShape(QScrollArea.NoFrame)
        area.setWidgetResizable(True)
        area.setWidget(content)
        self.addTab(area, name)
        return form

    @staticmethod
    def _spin(value: int, minimum: int, maximum: int, suffix: str = "") -> QSpinBox:
        field = QSpinBox()
        field.setRange(minimum, maximum)
        field.setValue(value)
        field.setSuffix(suffix)
        return field

    @staticmethod
    def _note(text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setProperty("role", "muted")
        return label

    @staticmethod
    def _picker(field: QLineEdit, choose) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        button = QPushButton("浏览…")
        button.clicked.connect(choose)
        layout.addWidget(field, 1)
        layout.addWidget(button)
        return row

    def _update_source(self) -> None:
        source = self.source.currentData()
        self.capture_form.setRowVisible(self.file_row, source == "file")
        for field in (self.srt_port, self.srt_secret):
            self.capture_form.setRowVisible(field, source == 'srt')
        suffix = "&passphrase=同一密码&pbkeylen=16" if self.srt_secret.text() else ""
        self.source_hint.setText({
            "desktop": "采集主显示器。",
            "srt": (f"先开始采集，再在另一台电脑的 OBS 自定义推流。将下方 IP 和密码替换为实际值。\nsrt://本机IP:{self.srt_port.value()}?mode=caller{suffix}\n"
                    "只接收视频。仅在可信局域网使用，密码保存在本机配置。"),
            "obs": "先在 OBS 点「启动虚拟摄像头」，再应用设置。",
            "file": "选择 RGB24 原始视频，画质须与文件的帧尺寸一致。",
        }[source])

    def _update_reaction(self):
        mode = self.reaction.currentData()
        if not self.vlm.isChecked():
            text = "开启视频小模型后，画面回应方式才会生效。主动提问不受影响。"
        else:
            text = {
                "auto": "普通提示显示在本机，重要画面可主动交给 Agent。",
                "local": "画面短提示显示在本机，只有主动提问交给 Agent。",
                "quiet": "关闭自动提示和自动投递。小模型仍会分析并记录画面。",
            }[mode]
        self.mode_hint.setText(text)

    def _update_endpoint(self) -> None:
        self.endpoint.setText(f"http://127.0.0.1:{self.port.value()}/mcp")

    @staticmethod
    def _voice_selector(value: str, placeholder: str) -> QComboBox:
        field = QComboBox()
        field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        field.setMinimumContentsLength(7)
        field.setEditable(True)
        field.setInsertPolicy(QComboBox.NoInsert)
        field.lineEdit().setPlaceholderText(placeholder)
        field.setEditText(value)
        return field

    def _update_voice_source(self) -> None:
        source = self.voice_source.currentData()
        self.voice_form.setRowVisible(self.voice_target, source in ("device", "application"))
        self.voice_hint.setText("")
        self.profile_button.setEnabled(not self.private and source in ("device", "tts_mic"))
        if source == "application":
            self.voice_targets.setCurrentWidget(self.voice_application)
            self._refresh_voice_targets()
        elif source in ("tts_mic", "tts_playback"):
            self.voice_hint.setText("两端 Personal-TTS 启用分轨。建议选择远端麦克风，避开游戏角色与队友的播放声。")
        elif source == "device":
            self.voice_targets.setCurrentWidget(self.voice_device)
        else:
            self.voice_hint.setText("采集 Windows 播放的声音。麦克风可在「录音设备」中单独选择。")

    def _refresh_voice_targets(self) -> None:
        application = self.voice_source.currentData() == "application"
        try:
            options = audio_applications() if application else audio_devices()
        except (OSError, RuntimeError, TimeoutExpired) as error:
            self.voice_hint.show()
            self.voice_hint.setText(f"读取音源失败：{error}")
            return
        field = self.voice_targets.currentWidget()
        selected = field.currentText()
        field.clear()
        if not application:
            field.addItem("")
        field.addItems(options)
        field.setEditText(selected)
        self.voice_hint.setText("" if options else "当前没有可用的音源。")

    def _pick_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择原始视频", self.file.text(),
                                              "原始视频 (*.rgb *.raw *.rgb24);;所有文件 (*)")
        if path:
            self.file.setText(path)

    def _pick_directory(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择录像目录", self.directory.text())
        if path:
            self.directory.setText(path)

    def _remember_vad(self, enabled):
        if not self.verify.isChecked():
            self._vad_preference = enabled

    def _update_speaker(self):
        enabled = self.verify.isChecked()
        self.similarity.setEnabled(enabled)
        self.clear_profile.setEnabled(bool(self.profile))
        self.vad.setChecked(enabled or self._vad_preference)
        self.vad.setEnabled(not enabled)
        self.vad.setText('人声检测断句（声纹需要）' if enabled else '人声检测断句')
        status = '已登记' if self.profile else '未登记，请用本机或远端麦克风登记'
        self.speaker_hint.setText(f'{status}。声纹比对使用唤醒后的提问，阈值越高越严格。')

    def _clear_speaker(self):
        self.profile = []
        self.verify.setChecked(False)
        self._update_speaker()
        self.profile_button.setText('登记我的声音')
        self.voice_hint.setText('保存并应用后清除本机声纹。')

    def _enroll_speaker(self):
        if self.private:
            return
        missing = [v for k, v in issues().items() if k in ("语音环境", "声纹筛选")]
        if missing:
            QMessageBox.information(self, "声纹筛选", "；".join(missing))
            return
        from .speaker_dialog import SpeakerDialog
        source = self.voice_source.currentData()
        if source not in ('device', 'tts_mic'):
            self.voice_hint.setText('请先选择录音设备或 Personal-TTS 远端麦克风。')
            return
        if self.on_voice_enrollment:
            self.on_voice_enrollment(True)
        try:
            dialog = SpeakerDialog(source == 'tts_mic', self.voice_device.currentText().strip(), self)
            self.dialog = dialog
            if dialog.exec():
                self.profile = dialog.profile
                self.verify.setChecked(True)
                self._update_speaker()
                self.profile_button.setText('重新登记我的声音')
                self.voice_hint.setText('已登记，请保存并应用。建议先用仅测试模式核对相似度。')
            dialog.deleteLater()
        finally:
            self.dialog = None
            if self.on_voice_enrollment:
                self.on_voice_enrollment(False)

    def _record_wake_word(self) -> None:
        if self.private:
            return
        words = parse_voice_wake_words(self.voice_wake_word.text())
        if not words:
            self.voice_hint.setText("先填写要登记的唤醒词，用 / 分隔多个词。")
            self.voice_wake_word.setFocus()
            return
        if self.on_voice_enrollment:
            self.on_voice_enrollment(True)
        try:
            dialog = WakeRecordingDialog(words, self.wake_recordings, self.voice_device.currentText(), self)
            self.dialog = dialog
            if dialog.exec():
                self.wake_recordings = dialog.recordings
            dialog.deleteLater()
        finally:
            self.dialog = None
            if self.on_voice_enrollment:
                self.on_voice_enrollment(False)

    def read(self, previous: Settings) -> Settings:
        wake_words = parse_voice_wake_words(self.voice_wake_word.text())
        recordings = {word: self.wake_recordings[word] for word in wake_words if word in self.wake_recordings}
        shortcuts = {k: edit.text().strip() for k, edit in self.shortcuts.items() if edit.text().strip()}
        settings = replace(previous, source=self.source.currentData(),
                           shortcuts=shortcuts, start_minimized=self.minimized.isChecked(),
                           srt_port=self.srt_port.value(), srt_secret=self.srt_secret.text(),
                           reaction_mode=self.reaction.currentData(), voice_profile=list(self.profile),
                           voice_verify=self.verify.isChecked(), voice_vad=self._vad_preference,
                           voice_similarity=self.similarity.value(), voice_threshold=self.threshold.value(),
                           voice_test=self.test_voice.isChecked(), voice_independent=self.independent.isChecked(),
                           resolution=self.resolution.currentData(), fps=self.fps.value(),
                           file_path=self.file.text().strip(), cells=self.cells.value(),
                           sheet_width=self.sheet_width.value(), heartbeat_sec=self.heartbeat.value(),
                           cold_backup=self.recording.isChecked(), cold_backup_height=self.record_height.value(),
                           cold_backup_fps=self.record_fps.value(), cold_backup_dir=self.directory.text().strip(),
                           archive_retention_minutes=self.retention.value(), vlm_enabled=self.vlm.isChecked(),
                           vlm_url=self.url.text().strip(), vlm_model=self.model.text().strip(),
                           wake_interval_sec=self.wake.value(), mcp_enabled=self.mcp.isChecked(),
                           port=self.port.value(), voice_enabled=self.voice.isChecked(),
                           voice_asr_resident=self.asr_resident.isChecked(),
                           voice_source=self.voice_source.currentData(),
                           voice_device=self.voice_device.currentText().strip(),
                           voice_application=self.voice_application.currentText().strip(),
                           voice_wake_word="/".join(wake_words), voice_wake_recordings=recordings)
        if settings.voice_verify and not settings.voice_profile:
            raise ValueError("请先登记我的声音，或关闭声纹筛选")
        if settings.source == 'srt' and settings.srt_secret and not re.fullmatch('[a-zA-Z0-9_-]{10,79}', settings.srt_secret):
            raise ValueError("SRT 密码请使用 10–79 位字母、数字、下划线或短横线")
        if settings.voice_enabled and not settings.voice_wake_word:
            raise ValueError("请填写语音唤醒词")
        if settings.voice_enabled:
            if self.speech_setup.worker:
                raise ValueError("请等待语音环境准备完成后再启用语音。")
            missing = speech_issues(verify=settings.voice_verify)
            if missing:
                raise ValueError("；".join(missing) + "。请查看「环境与模型」，或先关闭语音唤醒。")
            for word in wake_words:
                if word not in recordings:
                    try:
                        keyword_tokens(word)
                    except (OSError, ImportError) as error:
                        raise ValueError(f"离线唤醒组件不可用：{error}") from error
        if settings.voice_enabled and settings.voice_source == "application" and not settings.voice_application:
            raise ValueError("请选择要收听的软件")
        if settings.source == "file":
            path = Path(settings.file_path)
            if not path.is_file():
                raise ValueError("请选择有效的 RGB24 回放文件")
            width, height = settings.capture_size
            size = path.stat().st_size
            if not size or size % (width * height * 3):
                raise ValueError(f"回放文件大小与 RGB24 {width} × {height} 不匹配")
        if settings.vlm_enabled:
            Vlm(settings.vlm_url, settings.vlm_model)
            if not settings.vlm_model:
                raise ValueError("请填写模型标识")
        return settings
