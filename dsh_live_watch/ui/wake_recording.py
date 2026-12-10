"""Two-example wake-word enrollment from a local recording device."""
from PySide6.QtCore import QThread
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout,
)

from ..runtime import spawn
from ..sources.recorded_wake import SAMPLES_REQUIRED, make_sample, validate_samples
from ..sources.voice import audio_devices, microphone_command


class _Recorder(QThread):
    def __init__(self, device, parent):
        super().__init__(parent)
        self.device = device
        self.sample = None
        self.error = ''

    def run(self):
        try:
            result = spawn.run([*microphone_command(self.device), '-t', '3', '-f', 's16le', 'pipe:1'], timeout=8)
            if result.returncode:
                raise RuntimeError(result.stderr.decode('utf-8', errors='replace').strip())
            self.sample = make_sample(result.stdout)
        except Exception as error:
            self.error = str(error)


class WakeRecordingDialog(QDialog):
    def __init__(self, words, recordings, preferred_device, parent=None):
        super().__init__(parent)
        self.setWindowTitle('录音登记唤醒词')
        self.setMinimumWidth(400)
        self.recordings = dict(recordings)
        self.pending = []
        self.worker = None
        self.word = QComboBox()
        self.word.addItems(words)
        self.device = QComboBox()
        self.device_error = ''
        try:
            self.device.addItems(audio_devices())
        except Exception as error:
            self.device_error = str(error)
        if preferred_device in [self.device.itemText(i) for i in range(self.device.count())]:
            self.device.setCurrentText(preferred_device)
        form = QFormLayout()
        form.addRow('唤醒词', self.word)
        form.addRow('录音设备', self.device)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.record = QPushButton()
        self.record.clicked.connect(self._record)
        self.clear = QPushButton('清除该词录音')
        self.clear.clicked.connect(self._clear)
        buttons = QHBoxLayout()
        buttons.addWidget(self.record)
        buttons.addWidget(self.clear)
        buttons.addStretch()
        self.closing = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.closing.accepted.connect(self.accept)
        self.closing.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.status)
        layout.addLayout(buttons)
        layout.addWidget(self.closing)
        self.word.currentIndexChanged.connect(self._selection_changed)
        self.device.currentIndexChanged.connect(self._selection_changed)
        self._refresh()

    def _refresh(self, message=''):
        busy = self.worker is not None
        enrolled = self.word.currentText() in self.recordings
        self.word.setEnabled(not busy)
        self.device.setEnabled(not busy)
        self.clear.setEnabled(not busy and enrolled)
        self.record.setEnabled(not busy and self.device.count() > 0)
        self.closing.setEnabled(not busy)
        self.closing.button(QDialogButtonBox.Ok).setEnabled(not self.pending)
        self.record.setText(f'录制第 {len(self.pending) + 1} 次')
        if message:
            self.status.setText(message)
        elif self.device_error:
            self.status.setText(f'录音设备读取失败：{self.device_error}')
        elif not self.device.count():
            self.status.setText('未找到可用的录音设备。')
        elif enrolled:
            self.status.setText('已登记两条样音。可以重新录制，或清除录音后按文字发音检测。')
        else:
            self.status.setText('每次录制 3 秒。开始后只念一遍唤醒词，两次尽量使用相同读法。')

    def _selection_changed(self, _index):
        self.pending.clear()
        self._refresh()

    def _clear(self):
        self.recordings.pop(self.word.currentText(), None)
        self.pending.clear()
        self._refresh('已清除。应用设置后，该词按文字转换的发音检测。')

    def _record(self):
        self.worker = _Recorder(self.device.currentText(), self)
        self.worker.finished.connect(self._recorded)
        self._refresh(f'正在录制第 {len(self.pending) + 1} 次，请说「{self.word.currentText()}」。')
        self.worker.start()

    def _recorded(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        if worker.error:
            self._refresh(f'录音未登记：{worker.error}')
            return
        self.pending.append(worker.sample)
        if len(self.pending) < SAMPLES_REQUIRED:
            self._refresh('已录制第 1 次，请用相同读法再录一次。')
            return
        try:
            validate_samples(self.pending)
            self.recordings[self.word.currentText()] = self.pending.copy()
            message = '录音已登记。点击确定，再保存并应用设置。'
        except ValueError as error:
            message = str(error)
        self.pending.clear()
        self._refresh(message)

    def reject(self):
        if self.worker is None:
            super().reject()
