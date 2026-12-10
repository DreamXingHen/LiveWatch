"""Local query-by-example matching for user-recorded wake words."""
from __future__ import annotations

import numpy as np

from .wake_words import RATE, WakeMatch

FRAMES = 36
COEFFICIENTS = 12
SAMPLES_REQUIRED = 2
MIN_SECONDS = .30
MAX_SECONDS = 2.4

_WINDOW = np.hanning(400)
_BINS = np.fft.rfftfreq(512, 1 / RATE)
_MEL = 2595 * np.log10(1 + _BINS / 700)
_EDGES = np.linspace(_MEL[3], _MEL[-16], 28)
_FILTERS = np.maximum(0, np.minimum(
    (_MEL[None, :] - _EDGES[:-2, None]) / np.diff(_EDGES)[:-1, None],
    (_EDGES[2:, None] - _MEL[None, :]) / np.diff(_EDGES)[1:, None],
))
_DCT = np.cos(np.pi / 26 * (np.arange(26)[:, None] + .5) * np.arange(1, COEFFICIENTS + 1))


def _features(samples: np.ndarray):
    frames = np.lib.stride_tricks.sliding_window_view(samples, 400)[::160]
    power = np.abs(np.fft.rfft(frames * _WINDOW, 512, axis=1)) ** 2
    cepstra = np.log(np.maximum(power @ _FILTERS.T, 1e-8)) @ _DCT
    x = np.linspace(0, len(cepstra) - 1, FRAMES)
    grid = np.arange(len(cepstra))
    resized = np.stack([np.interp(x, grid, channel) for channel in cepstra.T], axis=1)
    norms = np.linalg.norm(resized, axis=1, keepdims=True)
    return (resized / np.maximum(norms, 1e-8)).astype(np.float32)


def _speech_bounds(samples: np.ndarray):
    frames = samples[:samples.size // 160 * 160].reshape(-1, 160)
    levels = np.sqrt(np.mean(frames * frames, axis=1))
    voiced = np.flatnonzero(levels >= max(.006, .085 * levels.max(initial=0)))
    if voiced.size == 0:
        return 0, 0
    return max(0, voiced[0] - 2) * 160, min(len(frames), voiced[-1] + 3) * 160


def _distance(left: np.ndarray, right: np.ndarray) -> float:
    costs = np.maximum(0, 1 - left @ right.T)
    previous = np.full(FRAMES + 1, np.inf)
    previous[0] = 0
    for i in range(1, FRAMES + 1):
        current = np.full_like(previous, np.inf)
        for j in range(max(1, i - 4), min(FRAMES, i + 4) + 1):
            cost = costs[i - 1, j - 1]
            current[j] = min(previous[j - 1] + 2 * cost, previous[j] + cost, current[j - 1] + cost)
        previous = current
    return float(previous[-1] / (FRAMES * 2))


def make_sample(pcm: bytes) -> dict:
    samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768
    first, last = _speech_bounds(samples)
    duration = (last - first) / RATE
    if not MIN_SECONDS <= duration <= MAX_SECONDS:
        raise ValueError('请在安静环境里只念一遍唤醒词，时长约 0.3–2.4 秒')
    return {'duration': round(duration, 3), 'features': _features(samples[first:last]).round(4).tolist()}


def _template(sample: dict):
    features = np.asarray(sample['features'], dtype=np.float32)
    duration = float(sample['duration'])
    if (features.shape != (FRAMES, COEFFICIENTS) or not np.isfinite(features).all()
            or not MIN_SECONDS <= duration <= MAX_SECONDS):
        raise ValueError('录音模板无效，请重新登记')
    return duration, features


def validate_samples(samples: list[dict]) -> None:
    if len(samples) != SAMPLES_REQUIRED:
        raise ValueError(f'请录制 {SAMPLES_REQUIRED} 次相同唤醒词')
    (_, first), (_, second) = map(_template, samples)
    if _distance(first, second) > .16:
        raise ValueError('两条录音差异较大，请用接近的语速录制同一个词')


class RecordedWakeWords:
    def __init__(self, recordings: dict[str, list[dict]]):
        self.templates = {}
        windows = set()
        for label, samples in recordings.items():
            validate_samples(samples)
            first, second = map(_template, samples)
            similarity = _distance(first[1], second[1])
            threshold = min(.17, max(.09, similarity + .045))
            self.templates[label] = (first, second, threshold)
            duration = (first[0] + second[0]) / 2
            for speed in (.86, 1, 1.16):
                seconds = min(MAX_SECONDS + .2, duration * speed + .08)
                windows.add(round(seconds * 100) * (RATE // 100))
        self.windows = sorted(windows)

    def match(self, samples: np.ndarray) -> WakeMatch | None:
        start, end = _speech_bounds(samples)
        duration = (end - start) / RATE
        if not MIN_SECONDS <= duration <= MAX_SECONDS:
            return None
        candidates = [(label, a, b, threshold) for label, (a, b, threshold) in self.templates.items()
                      if .80 * min(a[0], b[0]) <= duration <= 1.25 * max(a[0], b[0])]
        if not candidates:
            return None
        features = _features(samples[start:end])
        best = None
        for label, a, b, threshold in candidates:
            score = max(_distance(features, a[1]), _distance(features, b[1]))
            if score <= threshold and (best is None or score < best[0]):
                best = (score, label)
        return WakeMatch(best[1], end) if best else None

    def match_rolling(self, samples: np.ndarray) -> WakeMatch | None:
        for length in self.windows:
            start = samples.size - length
            if start >= 0:
                match = self.match(samples[start:])
                if match:
                    return WakeMatch(match.word, start + match.end_sample)
        return None
