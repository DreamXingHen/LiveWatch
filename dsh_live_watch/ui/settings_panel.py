"""Editable settings in the main window. The app applies a single snapshot."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox, QTabWidget, QWidget,
)

from ..config import RESOLUTIONS, Settings
from ..sources.vlm import Vlm

SOURCE_NAMES = {"desktop": "桌面", "obs": "OBS 虚拟摄像头", "file": "原始视频文件"}


class SettingsPanel(QTabWidget):
    def __init__(self, settings: Settings):
        super().__init__()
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
        capture = self._tab("采集")
        capture.addRow("画面来源", self.source)
        capture.addRow(self.source_hint)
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

        self.vlm = QCheckBox("启用本地小模型分流")
        self.vlm.setChecked(settings.vlm_enabled)
        self.url = QLineEdit(settings.vlm_url)
        self.model = QLineEdit(settings.vlm_model)
        self.wake = self._spin(settings.wake_interval_sec, 0, 86400, " 秒")
        self.wake.setSpecialValueText("自动")
        vlm = self._tab("小模型")
        vlm.addRow(self.vlm)
        vlm.addRow("服务地址", self.url)
        vlm.addRow("模型标识", self.model)
        vlm.addRow("概览间隔", self.wake)
        vlm.addRow(self._note("默认地址 127.0.0.1:9931 会自动启动随附模型。自定义地址连接已有的本机模型服务。"))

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
        self.voice = QCheckBox("启用麦克风唤醒与中文离线转录")
        self.voice.setChecked(settings.voice_enabled)
        self.voice_device = QLineEdit(settings.voice_device)
        self.voice_device.setPlaceholderText("留空使用首个 DirectShow 麦克风")
        self.voice_wake_word = QLineEdit(settings.voice_wake_word)
        self.voice_wake_word.setMaxLength(40)
        self.voice_status = self._note("")
        mcp.addRow(self.voice)
        mcp.addRow("输入设备", self.voice_device)
        mcp.addRow("唤醒词", self.voice_wake_word)
        mcp.addRow(self.voice_status)
        self.source.currentIndexChanged.connect(self._update_source)
        self.port.valueChanged.connect(self._update_endpoint)
        self._update_source()
        self._update_endpoint()

    def _tab(self, name: str) -> QFormLayout:
        content = QWidget()
        form = QFormLayout(content)
        form.setContentsMargins(16, 18, 16, 18)
        form.setVerticalSpacing(13)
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
        self.file_row.setEnabled(source == "file")
        self.source_hint.setText({
            "desktop": "采集主显示器。",
            "obs": "先在 OBS 点「启动虚拟摄像头」，再应用设置。",
            "file": "选择 RGB24 原始视频，画质须与文件的帧尺寸一致。",
        }[source])

    def _update_endpoint(self) -> None:
        self.endpoint.setText(f"http://127.0.0.1:{self.port.value()}/mcp")

    def _pick_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择原始视频", self.file.text(),
                                              "原始视频 (*.rgb *.raw *.rgb24);;所有文件 (*)")
        if path:
            self.file.setText(path)

    def _pick_directory(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择录像目录", self.directory.text())
        if path:
            self.directory.setText(path)

    def read(self, previous: Settings) -> Settings:
        settings = replace(previous, source=self.source.currentData(),
                           resolution=self.resolution.currentData(), fps=self.fps.value(),
                           file_path=self.file.text().strip(), cells=self.cells.value(),
                           sheet_width=self.sheet_width.value(), heartbeat_sec=self.heartbeat.value(),
                           cold_backup=self.recording.isChecked(), cold_backup_height=self.record_height.value(),
                           cold_backup_fps=self.record_fps.value(), cold_backup_dir=self.directory.text().strip(),
                           archive_retention_minutes=self.retention.value(), vlm_enabled=self.vlm.isChecked(),
                           vlm_url=self.url.text().strip(), vlm_model=self.model.text().strip(),
                           wake_interval_sec=self.wake.value(), mcp_enabled=self.mcp.isChecked(),
                           port=self.port.value(), voice_enabled=self.voice.isChecked(),
                           voice_device=self.voice_device.text().strip(),
                           voice_wake_word=self.voice_wake_word.text().strip())
        if settings.voice_enabled and not settings.voice_wake_word:
            raise ValueError("请填写语音唤醒词")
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
