"""Offline keyword detection before speech transcription."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unicodedata import category, normalize

import numpy as np

from ..paths import MODELS_DIR

RATE = 16000
BLOCK_SAMPLES = RATE // 10
MODEL_DIR = MODELS_DIR / 'Zipformer-KWS-ZH-EN'
MODEL_FILES = ('encoder.onnx', 'decoder.onnx', 'joiner.onnx', 'tokens.txt', 'en.phone')
WORD_PART = re.compile(r"[\u3400-\u9fff]+|[a-zA-Z]+(?:'[a-zA-Z]+)*|[^\s]")
DIGITS = dict(zip('0123456789', '零一二三四五六七八九'))


@lru_cache(maxsize=1)
def _tables(directory: Path):
    for name in MODEL_FILES:
        path = directory / name
        if not path.is_file() or not path.stat().st_size:
            raise FileNotFoundError(f'缺少声学唤醒模型文件 {name}')
    tokens = {line.split()[0] for line in (directory / 'tokens.txt').read_text(encoding='utf-8').splitlines() if line}
    english = {}
    with (directory / 'en.phone').open(encoding='utf-8') as source:
        for line in source:
            word, *sounds = line.split()
            english.setdefault(word, sounds)
    return tokens, english


def keyword_tokens(word: str, directory: Path = MODEL_DIR) -> tuple[str, ...]:
    from pypinyin import pinyin
    from pypinyin.contrib.tone_convert import to_finals_tone, to_initials

    allowed, english = _tables(directory)
    normalized = normalize('NFKC', word).replace('’', "'").translate(str.maketrans(DIGITS))
    phones = []
    for part in WORD_PART.findall(normalized):
        if part.upper() in english:
            phones.extend(english[part.upper()])
        elif '\u3400' <= part[0] <= '\u9fff':
            for (syllable, *_) in pinyin(part):
                initial = to_initials(syllable, strict=False)
                final = to_finals_tone(syllable, strict=False)
                phones.extend(piece for piece in (initial, final) if piece)
        elif not category(part[0]).startswith('P'):
            raise ValueError(f'无法转换「{word}」的发音，请修改文字或为它录音')
    if not phones or any(piece not in allowed for piece in phones):
        raise ValueError(f'无法转换「{word}」的发音，请修改文字或为它录音')
    return tuple(phones)


@dataclass(frozen=True)
class WakeMatch:
    word: str
    end_sample: int


class PhoneticWakeWords:
    def __init__(self, words: tuple[str, ...], directory: Path = MODEL_DIR, threshold=.25):
        from sherpa_onnx import KeywordSpotter

        pronunciations = {}
        for word in words:
            pronunciations.setdefault(keyword_tokens(word, directory), word)
        self.labels = tuple(pronunciations.values())
        with TemporaryDirectory(prefix='livewatch-kws-') as staging:
            keywords = Path(staging) / 'keywords.txt'
            keywords.write_text(''.join(f'{" ".join(tokens)} @kw{index}\n'
                                       for index, tokens in enumerate(pronunciations)), encoding='utf-8')
            self.spotter = KeywordSpotter(tokens=str(directory / 'tokens.txt'),
                                          encoder=str(directory / 'encoder.onnx'),
                                          decoder=str(directory / 'decoder.onnx'),
                                          joiner=str(directory / 'joiner.onnx'),
                                          keywords_file=str(keywords), keywords_threshold=threshold, num_threads=1)
        self.reset()

    def reset(self):
        self.stream = self.spotter.create_stream()
        self.samples = 0
        self.decoded = 0

    def feed(self, samples: np.ndarray) -> WakeMatch | None:
        self.samples += samples.size
        self.stream.accept_waveform(RATE, samples)
        while self.spotter.is_ready(self.stream):
            self.spotter.decode_stream(self.stream)
            self.decoded += int(.32 * RATE)  # Chunk shift of the bundled encoder.
            result = self.spotter.keyword_spotter.get_result(self.stream)
            if result.keyword:
                times = result.timestamps
                boundary = round((times[-1] + .06) * RATE) if times else self.decoded
                # Sherpa can reset its segment clock internally after silence. A
                # result always comes from the last few decoded frames.
                if not self.decoded - int(.40 * RATE) <= boundary <= self.samples:
                    boundary = self.decoded - int(.12 * RATE)
                return WakeMatch(self.labels[int(result.keyword[2:])], min(self.samples, max(0, boundary)))
        return None
