"""Decode microphone utterances with the bundled Mandarin CPU recognizer."""
from io import BytesIO
import wave

import numpy as np

from ..paths import MODELS_DIR

MODEL_DIR = MODELS_DIR / "Zipformer-CTC-Small-ZH-INT8"
MODEL_FILE = MODEL_DIR / "model.int8.onnx"
TOKENS_FILE = MODEL_DIR / "tokens.txt"


class MandarinTranscriber:
    def __init__(self) -> None:
        for path in (MODEL_FILE, TOKENS_FILE):
            if not path.is_file() or path.stat().st_size == 0:
                raise FileNotFoundError(f"缺少中文转录模型文件 {path.name}（{path.parent.name}）")

        import sherpa_onnx

        self._recognizer = sherpa_onnx.OfflineRecognizer.from_zipformer_ctc(
            model=str(MODEL_FILE), tokens=str(TOKENS_FILE), num_threads=1, provider="cpu",
        )

    def transcribe(self, audio: bytes) -> str:
        with wave.open(BytesIO(audio)) as wav:
            if (wav.getnchannels(), wav.getsampwidth()) != (1, 2):
                raise ValueError("转录需要 16 位单声道 PCM")
            rate = wav.getframerate()
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float32)
        if not samples.size:
            return ""
        samples *= 1 / 32768
        stream = self._recognizer.create_stream()
        stream.accept_waveform(rate, samples)
        self._recognizer.decode_stream(stream)
        return stream.result.text.strip()
