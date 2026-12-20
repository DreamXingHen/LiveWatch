"""Capture a recording device, an application, or Windows playback for local wake-word handling."""
from __future__ import annotations

from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, field
from io import BytesIO
import re
import subprocess
import threading
import time
import wave

import numpy as np

from ..config import parse_voice_wake_words
from .playback_marker import speaking
from ..paths import PROCESS_AUDIO, ffmpeg_path
from ..runtime import spawn
from .recorded_wake import MAX_SECONDS, RecordedWakeWords
from .transcription import MandarinTranscriber
from .wake_words import BLOCK_SAMPLES, RATE, PhoneticWakeWords

BLOCK_BYTES = BLOCK_SAMPLES * 2
_SEPARATORS = " \t\r\n，。！、？；：,.!?;:"


class UtteranceBuffer:
    """Keep a short pre-roll and finish a segment after silence or eight seconds."""
    def __init__(self):
        self._pre_roll = deque(maxlen=2)
        self._blocks = []
        self._speech_blocks = 0
        self._silent_blocks = 0

    @property
    def active(self) -> bool:
        return bool(self._blocks)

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


class WakeGate:
    """Spot a wake word, then collect one command from the same PCM stream."""

    def __init__(self, words, recordings, threshold=.25):
        self.vad = None
        text_words = tuple(word for word in words if word not in recordings)
        self.phonetic = PhoneticWakeWords(text_words, threshold=threshold) if text_words else None
        self.recorded = RecordedWakeWords(recordings) if recordings else None
        self.recent = deque(maxlen=10)
        self.position = 0
        self.command = None
        self.command_deadline = 0
        self.pending = bytearray()
        self._reset_listening()

    def _reset_listening(self):
        self.pre_roll = deque(maxlen=1)
        self.recorded_window = deque(maxlen=round((MAX_SECONDS + .3) * 10))
        self.speech_start = None
        self.quiet = 0

    def _listen(self, block):
        samples = np.frombuffer(block, dtype='<i2').astype(np.float32) / 32768
        audible = float(np.sqrt(np.mean(samples * samples))) >= .006
        start = self.position - samples.size
        if self.speech_start is None:
            if not audible:
                self.pre_roll.append(samples)
                return None, 0
            if self.phonetic:
                self.phonetic.reset()
            self.speech_start = start - sum(lead.size for lead in self.pre_roll)
            samples = np.concatenate((*self.pre_roll, samples))
            self.pre_roll.clear()
        self.quiet = 0 if audible else self.quiet + 1
        match = self.phonetic.feed(samples) if self.phonetic else None
        if match:
            return match.word, self.speech_start + match.end_sample
        if self.recorded:
            self.recorded_window.append(samples)
            recent = np.concatenate(self.recorded_window)
            if self.position - self.speech_start <= round((MAX_SECONDS + .3) * RATE):
                match = self.recorded.match(recent)
            if not match:
                match = self.recorded.match_rolling(recent)
            if match:
                return match.word, self.position - recent.size + match.end_sample
        if self.quiet >= 6:
            self._reset_listening()
            self.pre_roll.append(samples[-BLOCK_SAMPLES:])
        return None, 0

    def feed(self, block: bytes) -> tuple[str | None, bytes | None, bool]:
        self.position += len(block) // 2
        self.recent.append(block)
        expired = False
        if self.command is not None and self.position > self.command_deadline and not self.command.active:
            self.command = None
            self.pending.clear()
            self._reset_listening()
            expired = True
        word = None
        if self.command is None:
            word, end = self._listen(block)
            if word is None:
                return None, None, expired
            self.command = self.vad.reset() if self.vad else UtteranceBuffer()
            self.command_deadline = self.position + RATE * 5
            rewind = max(0, self.position - end) * 2
            if rewind:
                self.pending.extend(b''.join(self.recent)[-rewind:])
        else:
            self.pending.extend(block)
        while len(self.pending) >= BLOCK_BYTES:
            wav = self.command.feed(bytes(self.pending[:BLOCK_BYTES]))
            del self.pending[:BLOCK_BYTES]
            if wav is not None:
                self.command = None
                self.pending.clear()
                self._reset_listening()
                return word, wav, False
        return word, None, False


def audio_devices() -> list[str]:
    listing = spawn.run([ffmpeg_path(), '-hide_banner', '-list_devices', 'true', '-f', 'dshow', '-i', 'dummy'], timeout=5)
    for encoding in ('utf-8', 'gb18030'):
        try:
            devices = listing.stderr.decode(encoding)
            break
        except UnicodeDecodeError:
            devices = listing.stderr.decode('utf-8', errors='replace')
    return list(dict.fromkeys(re.findall(r'"([^"\r\n]+)"\s+\(audio\)', devices)))


def audio_applications() -> list[str]:
    result = spawn.run([str(PROCESS_AUDIO), '--list'], timeout=5)
    if result.returncode:
        raise RuntimeError(result.stderr.decode('utf-8', errors='replace').strip())
    return sorted(set(result.stdout.decode('utf-8').splitlines()), key=str.casefold)


def microphone_command(device: str) -> list[str]:
    return [ffmpeg_path(), '-nostdin', '-hide_banner', '-loglevel', 'error', '-f', 'dshow', '-i',
            f'audio={device}', '-ac', '1', '-ar', str(RATE)]


@dataclass
class _VoiceRun:
    wake_words: tuple[str, ...]
    application: str | None = None
    system: bool = False
    recordings: dict = field(default_factory=dict)
    options: dict = field(default_factory=dict)
    context: object = None
    snapshot: object = None
    verifier: object = None
    detector: str = '音量断句'
    clips: deque = field(default_factory=lambda: deque(maxlen=2))
    process: subprocess.Popen | None = None
    transcriber: Future[MandarinTranscriber] | None = None


class VoiceInput:
    def __init__(self, state):
        self.state = state
        self._run: _VoiceRun | None = None
        self._ready = threading.Condition()
        self._resident_enabled = False
        self._resident: Future[MandarinTranscriber] | None = None
        self._loading: Future[MandarinTranscriber] | None = None
        self._decode_lock = threading.Lock()

    def set_asr_resident(self, enabled: bool) -> None:
        with self._ready:
            if self._resident_enabled == enabled:
                return
            self._resident_enabled = enabled
            current = self._run.transcriber if self._run else None
            if enabled:
                self._resident = self._ensure_transcriber_locked(current)
            else:
                self._resident = None
            self._publish_asr_locked()

    def _ensure_transcriber_locked(self, current):
        if current is not None and (not current.done() or current.exception() is None):
            return current
        if self._loading is not None:
            return self._loading
        request = Future()
        self._loading = request
        threading.Thread(target=self._load_transcriber, args=(request,), name='asr-loader', daemon=True).start()
        return request

    def _load_transcriber(self, request):
        model, error = None, None
        try:
            model = MandarinTranscriber()
        except Exception as failure:
            error = failure
        with self._ready:
            self._loading = None
            if error is None:
                request.set_result(model)
            else:
                request.set_exception(error)
                if request is self._resident:
                    self.state.log(f'转录模型预加载失败：{error}', 'warn')
            self._publish_asr_locked()
            self._ready.notify_all()

    def _publish_asr_locked(self):
        request = self._resident if self._resident_enabled else (self._run.transcriber if self._run else None)
        if request is None:
            status, detail = 'idle', '未加载 · 首次语音提问时加载'
        elif not request.done():
            status, detail = 'loading', '正在加载中文转录模型'
        elif request.exception() is not None:
            status, detail = 'error', f'加载失败 · {request.exception()}'
        else:
            status = 'ready'
            detail = '已加载 · 常驻' if self._resident_enabled else '已加载 · 本次采集'
        self.state.set_voice_asr(status, detail, self._resident_enabled)

    def start(self, device: str, wake_word: str, on_question, *, application: str | None = None,
              system: bool = False, recordings: dict | None = None, snapshot=None, **options) -> None:
        self.stop()
        words = parse_voice_wake_words(wake_word)
        chosen = {word: samples for word, samples in (recordings or {}).items() if word in words}
        run = _VoiceRun(words, application, system, chosen, options=options, snapshot=snapshot)
        with self._ready:
            self._run = run
            self.state.set_voice('starting', '正在加载离线唤醒检测')
        threading.Thread(target=self._recognize, args=(run, device, on_question),
                         name='transcription', daemon=True).start()

    def stop(self) -> None:
        with self._ready:
            run, self._run = self._run, None
            process = run.process if run else None
            self._ready.notify_all()
            self.state.set_voice('off', '等待采集')
            self._publish_asr_locked()
        if process and process.poll() is None:
            process.kill()

    def is_current(self, run: _VoiceRun) -> bool:
        with self._ready:
            return self._run is run

    def _recognize(self, run: _VoiceRun, device: str, on_question) -> None:
        try:
            from .speech_filter import Speaker, SpeechBuffer, VAD_PATH
            gate = WakeGate(run.wake_words, run.recordings, run.options.get('threshold', .25))
            if run.options.get('vad') or run.options.get('verify'):
                if VAD_PATH.exists() or run.options.get('verify'):
                    gate.vad = SpeechBuffer()
                    run.detector = '人声断句'
                else:
                    self.state.log('未安装 Silero，使用音量断句', 'warn')
            if run.options.get('verify'):
                run.verifier = Speaker(run.options.get('profile', []))
                run.detector += ' · 声纹筛选'
        except Exception as error:
            self._fail(run, 'error', f'离线唤醒启动失败：{error}')
            return

        with self._ready:
            if self._run is not run:
                return
            self.state.set_voice('starting', '离线唤醒就绪，正在打开音源')
        threading.Thread(target=self._capture, args=(run, device, gate), name='voice-capture', daemon=True).start()

        while True:
            with self._ready:
                self._ready.wait_for(lambda: self._run is not run or run.clips)
                if self._run is not run:
                    return
                recorded_at, audio, *contexts = run.clips.popleft()
                if time.monotonic() - recorded_at > 6:
                    continue
            identity = ''
            if run.verifier:
                try:
                    score = run.verifier.score(audio)
                    identity = f'声纹相似度 {score:.2f} · '
                    if not score >= run.options['similarity']:
                        raise ValueError('与登记人不匹配')
                except Exception as error:
                    with self._ready:
                        if self._run is run:
                            self.state.set_voice('listening', f'{identity}已忽略 · {error}')
                    continue
            with self._ready:
                if self._run is not run:
                    return
                request = self._ensure_transcriber_locked(self._resident or run.transcriber)
                run.transcriber = request
                if self._resident_enabled:
                    self._resident = request
                self._publish_asr_locked()
                self.state.set_voice('transcribing', '正在本机转录')
                self._ready.wait_for(lambda: self._run is not run or request.done())
                if self._run is not run:
                    return
            try:
                with self._decode_lock:
                    if not self.is_current(run):
                        return
                    question = request.result().transcribe(audio).strip(_SEPARATORS)
            except Exception as error:
                with self._ready:
                    if self._run is run:
                        self.state.set_voice('asr_error', f'中文转录失败：{error}')
                        self.state.log(f'中文转录失败：{error}', 'warn')
                continue
            with self._ready:
                if self._run is not run:
                    return
                prefix = '仅测试 · 不投递 · ' if run.options.get('test') else ''
                self.state.set_voice('listening', prefix + identity + (
                    f'已识别：{question[:100]}' if question else self._listen_label(run)))
            if question and not run.options.get('test'):
                run.context = contexts[0] if contexts else None
                on_question(run, question)

    @staticmethod
    def _listen_label(run: _VoiceRun) -> str:
        return f'{run.detector} · 唤醒词「{" / ".join(run.wake_words)}」'

    def _fail(self, run: _VoiceRun, status: str, detail: str) -> None:
        with self._ready:
            if self._run is run:
                self._run = None
                self._ready.notify_all()
                self.state.set_voice(status, detail)
                self._publish_asr_locked()
                self.state.log(detail, 'warn')

    def _capture(self, run: _VoiceRun, device: str, gate: WakeGate) -> None:
        try:
            if run.options.get('track'):
                from .remote_audio import blocks
                self._feed(run, gate, 'Personal-TTS · ' + (
                    '远端麦克风' if run.options['track'] == 'tts_mic' else '远端播放声'),
                    blocks(lambda: self.is_current(run), run.options['track']))
                return
            while self.is_current(run):
                try:
                    self._process(run, device, gate)
                    return
                except RuntimeError as error:
                    if not run.application or run.application.startswith('-') or ' [PID ' in run.application:
                        raise
                    with self._ready:
                        if self._run is not run:
                            return
                        self.state.set_voice('waiting', f'等待软件恢复 · {error}')
                        self._ready.wait_for(lambda: self._run is not run, 3)
        except Exception as error:
            self._fail(run, 'error', f'语音采集失败：{error}')

    def _feed(self, run, gate, name, blocks):
        connected = None
        blocked = False
        context = None
        for block in blocks:
            if not self.is_current(run):
                return
            suppress = block is not None and speaking()
            if block is None or suppress:
                if connected is not False or blocked != suppress:
                    blocked = suppress
                    connected = False
                    context = None
                    gate.command = None
                    gate.recent.clear()
                    gate.pending.clear()
                    gate._reset_listening()
                    with self._ready:
                        if self._run is run:
                            if suppress:
                                self.state.set_voice('waiting', 'Personal-TTS 播报中 · 暂停唤醒')
                            elif run.options.get('track'):
                                self.state.set_voice('waiting', f'{name} · 等待连接，请检查两端分轨和配对')
                    if gate.phonetic:
                        gate.phonetic.reset()
                continue
            word, wav, expired = gate.feed(block)
            if word and run.snapshot:
                context = run.snapshot()
            if expired and not word:
                context = None
            with self._ready:
                if self._run is not run:
                    return
                if not connected or expired:
                    link = '已连接 · ' if run.options.get('track') else ''
                    self.state.set_voice('listening', f'{link}{name} · {self._listen_label(run)}')
                    connected = True
                if word:
                    self.state.set_voice('listening', f'检测到「{word}」，请说出问题')
                if wav is not None:
                    pair = (context, run.snapshot()) if run.snapshot else None
                    run.clips.append((time.monotonic(), wav, pair))
                    context = None
                    self._ready.notify_all()

    def _process(self, run, device, gate):
        process = None
        try:
            if run.system:
                name = 'Windows 系统播放声音'
                command = [str(PROCESS_AUDIO), '--system']
                stderr = subprocess.PIPE
            elif run.application is None:
                if not device:
                    devices = audio_devices()
                    if not devices:
                        raise RuntimeError('找不到可用的 DirectShow 录音设备')
                    device = devices[0]
                name = device
                command = [*microphone_command(device), '-f', 's16le', 'pipe:1']
                stderr = subprocess.DEVNULL
            else:
                if not run.application or run.application.startswith('-'):
                    raise RuntimeError('请选择要收听的软件')
                name = run.application
                command = [str(PROCESS_AUDIO), name]
                stderr = subprocess.PIPE
            with self._ready:
                if self._run is not run:
                    return
                process = run.process = spawn.popen(command, stderr=stderr, bufsize=BLOCK_BYTES)
            def blocks():
                while len(block := process.stdout.read(BLOCK_BYTES)) == BLOCK_BYTES:
                    yield block
                yield None
            self._feed(run, gate, name, blocks())
            if not self.is_current(run):
                return
            detail = process.stderr.read().decode('utf-8', errors='replace').strip() if process.stderr else ''
            raise RuntimeError(f'{name} · {detail or "音源已停止或没有输出"}')
        finally:
            if process is not None:
                if process.poll() is None:
                    process.kill()
                process.wait()
                process.stdout.close()
                if process.stderr:
                    process.stderr.close()

