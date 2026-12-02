"""Opt-in DirectShow microphone capture and local wake-word handling."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from io import BytesIO
import re
import subprocess
import threading
import time
import wave

import numpy as np

from ..paths import ffmpeg_path
from ..runtime import spawn
from .transcription import MandarinTranscriber

RATE = 16000
BLOCK_BYTES = RATE * 2 // 10
_SEPARATORS = " \t\r\n，。！、？；：,.!?;:"


def voice_question(text: str, wake_word: str) -> str | None:
    text = text.lstrip(_SEPARATORS)
    if text[:len(wake_word)].casefold() != wake_word.casefold():
        return None
    return text[len(wake_word):].strip(_SEPARATORS) or None


class UtteranceBuffer:
    """Keep a short pre-roll and finish a segment after silence or eight seconds."""
    def __init__(self):
        self._pre_roll = deque(maxlen=2)
        self._blocks = []
        self._speech_blocks = 0
        self._silent_blocks = 0

    def feed(self, block: bytes) -> bytes | None:
        samples = np.frombuffer(block, dtype='<i2').astype(np.float32)
        audible = float(np.sqrt(np.mean(samples * samples))) >= 280
        if not self._blocks and not audible:
            self._pre_roll.append(block)
            return None
        if not self._blocks:
            self._blocks.extend(self._pre_roll)
            self._pre_roll.clear()
        self._blocks.append(block)
        self._speech_blocks += int(audible)
        self._silent_blocks = 0 if audible else self._silent_blocks + 1
        if self._silent_blocks < 5 and len(self._blocks) < 80:
            return None
        speech = b''.join(self._blocks) if self._speech_blocks >= 2 else None
        self._blocks.clear()
        self._speech_blocks = self._silent_blocks = 0
        if speech is None:
            return None
        output = BytesIO()
        with wave.open(output, 'wb') as wav:
            wav.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
            wav.writeframes(speech)
        return output.getvalue()


def _default_microphone() -> str:
    listing = spawn.run([ffmpeg_path(), '-hide_banner', '-list_devices', 'true', '-f', 'dshow', '-i', 'dummy'], timeout=5)
    for encoding in ('utf-8', 'gb18030'):
        try:
            devices = listing.stderr.decode(encoding)
            break
        except UnicodeDecodeError:
            devices = listing.stderr.decode('utf-8', errors='replace')
    microphones = re.findall(r'"([^"\r\n]+)"\s+\(audio\)', devices)
    if not microphones:
        raise RuntimeError('找不到可用的 DirectShow 麦克风')
    return microphones[0]


@dataclass
class _VoiceRun:
    wake_word: str
    clips: deque = field(default_factory=lambda: deque(maxlen=2))
    process: subprocess.Popen | None = None
    awake_until: float = 0.0


class VoiceInput:
    def __init__(self, state):
        self.state = state
        self._run: _VoiceRun | None = None
        self._ready = threading.Condition()

    def start(self, device: str, wake_word: str, on_question) -> None:
        self.stop()
        run = _VoiceRun(wake_word)
        with self._ready:
            self._run = run
            self.state.set_voice('starting', '正在加载中文离线转录模型')
        threading.Thread(target=self._recognize, args=(run, device, on_question),
                         name='transcription', daemon=True).start()

    def stop(self) -> None:
        with self._ready:
            run, self._run = self._run, None
            process = run.process if run else None
            self._ready.notify_all()
            self.state.set_voice('off', '等待采集')
        if process and process.poll() is None:
            process.kill()

    def is_current(self, run: _VoiceRun) -> bool:
        with self._ready:
            return self._run is run

    def _recognize(self, run: _VoiceRun, device: str, on_question) -> None:
        try:
            recognizer = MandarinTranscriber()
        except Exception as error:
            self._fail(run, 'asr_error', f'中文转录启动失败：{error}')
            return

        with self._ready:
            if self._run is not run:
                return
            self.state.set_voice('starting', '中文转录就绪，正在打开麦克风')
        threading.Thread(target=self._capture, args=(run, device), name='microphone', daemon=True).start()

        while True:
            with self._ready:
                self._ready.wait_for(lambda: self._run is not run or run.clips)
                if self._run is not run:
                    return
                recorded_at, audio = run.clips.popleft()
                if time.monotonic() - recorded_at > 6:
                    continue
                self.state.set_voice('transcribing', '正在本机转录')
            try:
                text = recognizer.transcribe(audio)
            except Exception as error:
                with self._ready:
                    if self._run is run:
                        self.state.set_voice('asr_error', f'中文转录失败：{error}')
                        self.state.log(f'中文转录失败：{error}', 'warn')
                continue
            with self._ready:
                if self._run is not run:
                    return
                question = self._accept_text(run, text)
            if question:
                on_question(run, question)

    def _accept_text(self, run: _VoiceRun, text: str) -> str | None:
        now = time.monotonic()
        spoken = text.strip(_SEPARATORS)
        if spoken.casefold() == run.wake_word.casefold():
            run.awake_until = now + 5
            self.state.set_voice('listening', '已听到唤醒词，请说出问题')
            return None
        question = voice_question(spoken, run.wake_word)
        if spoken and now < run.awake_until:
            question = question or spoken
        if question:
            run.awake_until = 0
        detail = f'已识别：{question[:100]}' if question else f'中文离线收音 · 唤醒词「{run.wake_word}」'
        self.state.set_voice('listening', detail)
        return question

    def _fail(self, run: _VoiceRun, status: str, detail: str) -> None:
        with self._ready:
            if self._run is run:
                self._run = None
                self._ready.notify_all()
                self.state.set_voice(status, detail)
                self.state.log(detail, 'warn')

    def _capture(self, run: _VoiceRun, device: str) -> None:
        process = None
        try:
            device = device or _default_microphone()
            with self._ready:
                if self._run is not run:
                    return
                process = run.process = spawn.popen([
                    ffmpeg_path(), '-nostdin', '-hide_banner', '-loglevel', 'error', '-f', 'dshow', '-i',
                    f'audio={device}', '-ac', '1', '-ar', str(RATE), '-f', 's16le', 'pipe:1',
                ], stderr=subprocess.DEVNULL, bufsize=BLOCK_BYTES)
            utterances = UtteranceBuffer()
            first = True
            while len(block := process.stdout.read(BLOCK_BYTES)) == BLOCK_BYTES:
                wav = utterances.feed(block)
                with self._ready:
                    if self._run is not run:
                        return
                    if first:
                        self.state.set_voice('listening', f'中文离线收音 · {device}')
                        first = False
                    if wav is not None:
                        run.clips.append((time.monotonic(), wav))
                        self._ready.notify()
            raise RuntimeError(f'麦克风没有输出音频：{device}')
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            self._fail(run, 'error', f'语音采集失败：{error}')
        finally:
            if process is not None:
                if process.poll() is None:
                    process.kill()
                process.wait()
                process.stdout.close()

