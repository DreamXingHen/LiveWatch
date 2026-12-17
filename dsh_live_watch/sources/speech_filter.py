"""On-device speech boundaries and opt-in speaker verification at 16 kHz."""
from io import BytesIO
import wave

import numpy as np

from ..paths import MODELS_DIR

RATE = 16000
VAD_PATH = MODELS_DIR / 'silero_vad.onnx'
SPEAKER_PATH = MODELS_DIR / 'campplus.onnx'


def pcm(samples):
    return (np.asarray(samples) * 32768).clip(-32768, 32767).astype('<i2').tobytes()


class SpeechBuffer:
    def __init__(self):
        import sherpa_onnx as sherpa
        if not VAD_PATH.is_file():
            raise ValueError('缺少 silero_vad.onnx')
        config = sherpa.VadModelConfig()
        config.sample_rate = RATE
        model = config.silero_vad
        model.model = str(VAD_PATH)
        model.min_silence_duration = .42
        model.min_speech_duration = .18
        model.max_speech_duration = 8
        model.window_size = 512
        if not config.validate():
            raise ValueError('人声检测配置无效')
        self.detector = sherpa.VoiceActivityDetector(config, buffer_size_in_seconds=15)
        self.reset()

    def reset(self):
        self.detector.reset()
        self.pending = bytearray()
        return self

    @property
    def active(self):
        return self.detector.is_speech_detected()

    def feed(self, block):
        self.pending.extend(block)
        while len(self.pending) >= 1024:
            samples = np.frombuffer(self.pending[:1024], '<i2').astype(np.float32) / 32768
            del self.pending[:1024]
            self.detector.accept_waveform(samples)
            if not self.detector.empty():
                data = pcm(self.detector.front.samples)
                self.detector.pop()
                buf = BytesIO()
                with wave.open(buf, 'wb') as wav:
                    wav.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
                    wav.writeframes(data)
                return buf.getvalue()


def wav_pcm(data):
    with wave.open(BytesIO(data)) as wav:
        return wav.readframes(wav.getnframes())


def speech_only(data):
    buffer = SpeechBuffer()
    speech = []
    for offset in range(0, len(data) + RATE * 2, 1024):
        audio = buffer.feed(data[offset:offset+1024].ljust(1024, b'\0'))
        if audio:
            speech.append(wav_pcm(audio))
    return b''.join(speech)


def unit(values):
    v = np.asarray(values, np.float32)
    norm = np.linalg.norm(v)
    if v.ndim != 1 or not np.isfinite(norm) or norm < 1e-6:
        raise ValueError('声纹无效，请重新登记')
    return v / norm


class Speaker:
    def __init__(self, reference=None):
        import sherpa_onnx as sherpa
        if not SPEAKER_PATH.is_file():
            raise ValueError('缺少 campplus.onnx')
        config = sherpa.SpeakerEmbeddingExtractorConfig(model=str(SPEAKER_PATH), num_threads=1)
        if not config.validate():
            raise ValueError('声纹配置无效')
        self.model = sherpa.SpeakerEmbeddingExtractor(config)
        self.reference = None if reference is None else unit(reference)
        if self.reference is not None and self.reference.size != self.model.dim:
            raise ValueError('声纹版本不符，请重新登记')

    def embedding(self, data, minimum=.65):
        samples = np.frombuffer(data, '<i2').astype(np.float32) / 32768
        if samples.size < RATE * minimum:
            raise ValueError('人声太短，请说完整的一句话')
        stream = self.model.create_stream()
        stream.accept_waveform(RATE, samples)
        stream.input_finished()
        if not self.model.is_ready(stream):
            raise ValueError('未采集到清晰的人声')
        return unit(self.model.compute(stream))

    def score(self, wav):
        return float(self.embedding(wav_pcm(wav)) @ self.reference)

