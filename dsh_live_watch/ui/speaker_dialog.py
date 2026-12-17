"""Enroll an optional local voice reference from two separate utterances."""
import time
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout, QDialogButtonBox

from ..sources.speech_filter import Speaker, speech_only, unit
from ..sources.voice import audio_devices, microphone_command
from ..sources.remote_audio import blocks
from ..runtime import spawn


class _Sample(QThread):
    def __init__(self, remote, device, parent):
        super().__init__(parent)
        self.remote, self.device = remote, device
        self.error = ''

    def run(self):
        try:
            if self.remote:
                deadline = time.monotonic() + 7
                data = bytearray()
                for block in blocks(lambda: time.monotonic() < deadline):
                    if block is None:
                        data.clear()
                    else:
                        data.extend(block)
                        if len(data) >= 4 * 32000:
                            break
                if len(data) < 4 * 32000:
                    raise ValueError('请先在两台 Personal-TTS 上开启分轨并连接')
            else:
                device = self.device or next(iter(audio_devices()), '')
                if not device:
                    raise ValueError('未找到录音设备')
                result = spawn.run([*microphone_command(device), '-t', '4', '-f', 's16le', 'pipe:1'], timeout=10)
                if result.returncode:
                    raise ValueError('录音失败，请检查设备')
                data = result.stdout
            self.vector = Speaker().embedding(speech_only(data), minimum=1.6)
        except Exception as error:
            self.error = str(error)


class SpeakerDialog(QDialog):
    def __init__(self, remote, device, parent):
        super().__init__(parent)
        self.setWindowTitle('登记我的声音')
        self.remote, self.device = remote, device
        self.first = self.worker = None
        self.profile = []
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('音源 · ' + ('远端麦克风' if remote else device or '首个录音设备')))
        layout.addWidget(QLabel('请戴上耳机，分两次各说 4 秒不同的话。只保存本地声纹向量。'))
        self.status = QLabel('第一句可以说「帮我看看现在画面里发生了什么」。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.button = QPushButton('开始录制第一句')
        self.button.clicked.connect(self.record)
        layout.addWidget(self.button)
        self.cancel = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.cancel.rejected.connect(self.reject)
        layout.addWidget(self.cancel)

    def record(self):
        self.button.setEnabled(False)
        self.cancel.setEnabled(False)
        self.status.setText('录音中，请自然说话…')
        self.worker = _Sample(self.remote, self.device, self)
        self.worker.finished.connect(self.finish)
        self.worker.start()

    def finish(self):
        sample, self.worker = self.worker, None
        sample.deleteLater()
        self.button.setEnabled(True)
        self.cancel.setEnabled(True)
        if sample.error:
            self.status.setText(sample.error)
        elif self.first is None:
            self.first = sample.vector
            self.status.setText('再说一句不同的话，比如「今天想和你一起玩一会儿游戏」。')
            self.button.setText('开始录制第二句')
        elif float(self.first @ sample.vector) < .55:
            self.status.setText('两次声音差异较大，请减少背景声后重新录制。')
            self.first = None
            self.button.setText('重新录制第一句')
        else:
            self.profile = unit(self.first + sample.vector).tolist()
            self.accept()

    def reject(self):
        if self.worker is None:
            super().reject()

