"""User-initiated speech environment setup. Only the GUI thread touches widgets."""
from contextlib import nullcontext
import threading

from PySide6.QtCore import QThread, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QVBoxLayout, QWidget,
)

from ..environment_setup import SetupCancelled, setup_environment, venv_status
from ..paths import ROOT


class SetupWorker(QThread):
    line = Signal(str)
    progress = Signal(int, str)

    def __init__(self, parent):
        super().__init__(parent)
        self.stop = threading.Event()
        self.result = 'failed'

    def run(self):
        try:
            path = ROOT / 'logs/environment.log'
            path.parent.mkdir(exist_ok=True)
            stream = path.open('w', encoding='utf-8')
        except OSError:
            self.line.emit('日志目录不可写，进度仅在窗口显示。')
            stream = None
        with stream or nullcontext():
            def log(text):
                self.line.emit(text)
                if stream:
                    try:
                        print(text, file=stream, flush=True)
                    except OSError:
                        pass

            def progress(value, text):
                self.progress.emit(-1 if value is None else value, text)

            try:
                setup_environment(ROOT, log=log, progress=progress, cancel_event=self.stop)
            except SetupCancelled:
                self.result = 'cancelled'
                log('已停止，可重新点击准备环境。')
            except Exception as exc:
                log(f'准备失败：{exc}')
            else:
                self.result = 'ready'
                log('语音依赖校验通过。请按需放入模型并重新检测。')


class SpeechSetup(QWidget):
    refreshed = Signal()
    stopped = Signal()

    def __init__(self):
        super().__init__()
        self.worker = None
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.PlainText)
        box.addWidget(self.info)
        buttons = QHBoxLayout()
        self.start_button = QPushButton('自动创建 .venv')
        self.stop_button = QPushButton('停止')
        self.stop_button.setEnabled(False)
        self.start_button.clicked.connect(self.start)
        self.stop_button.clicked.connect(self.cancel)
        buttons.addWidget(self.start_button, 1)
        buttons.addWidget(self.stop_button)
        box.addLayout(buttons)
        self.bar = QProgressBar()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(400)
        self.log.setFixedHeight(112)
        for widget in (self.bar, self.log):
            box.addWidget(widget)
            widget.hide()

    def refresh(self, needs_packages):
        if self.worker:
            return
        state, detail = venv_status(ROOT)
        self.start_button.setText({
            'missing': '自动创建 .venv', 'broken': '重建 .venv',
            'incomplete': '修复 .venv', 'ready': '校验并修复 .venv',
        }[state])
        if state == 'missing' and not needs_packages:
            detail = '已有可用的语音依赖，无需重复创建 .venv。'
        self.info.setText(detail)

    @Slot()
    def start(self):
        if self.worker:
            return
        if QMessageBox.question(
            self, '准备语音环境',
            '将校验或创建 LiveWatch 目录下的 .venv。\n\n'
            '优先复用 Python 3.13 x64。找不到时，从 python.org 下载约 30 MB 的安装包，'
            '校验后为当前用户安装到 runtime/python313，不修改 PATH。\n'
            '从 PyPI 安装 requirements-speech.txt 中的 sherpa-onnx、pypinyin 和所需依赖。'
            '重建前会把旧环境保留在 .setup 目录。\n\n'
            '不会下载模型或修改 Personal-TTS。继续吗？',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        self.log.clear()
        self.log.show()
        self.bar.show()
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        worker = self.worker = SetupWorker(self)
        self.on_progress(-1, '正在检查语音环境…')
        worker.line.connect(self.log.appendPlainText, Qt.QueuedConnection)
        worker.progress.connect(self.on_progress, Qt.QueuedConnection)
        worker.finished.connect(self.finish, Qt.QueuedConnection)
        worker.start()

    @Slot(int, str)
    def on_progress(self, value, text):
        if not self.worker or not self.worker.stop.is_set():
            self.info.setText(text)
        self.bar.setRange(0, 0 if value < 0 else 100)
        if value >= 0:
            self.bar.setValue(value)

    @Slot()
    def cancel(self):
        if self.worker:
            self.worker.stop.set()
            self.stop_button.setEnabled(False)
            self.info.setText('正在停止。如果 Windows 正在安装 Python，将先等待安装完成。')

    @Slot()
    def finish(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if worker.result == 'ready' else 0)
        self.refreshed.emit()
        if worker.result != 'ready':
            self.info.setText('已停止，可重试。' if worker.result == 'cancelled' else '准备失败，请查看下方日志后重试。')
        self.stopped.emit()
