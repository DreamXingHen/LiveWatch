"""Pure preset matching and normalized region operations."""
from __future__ import annotations

import numpy as np


def valid_rect(rect: object) -> bool:
    if not isinstance(rect, (list, tuple)) or len(rect) != 4:
        return False
    if any(type(value) not in (int, float) or not 0 <= value <= 1 for value in rect):
        return False
    x, y, w, h = rect
    return w > 0 and h > 0 and x + w <= 1.000001 and y + h <= 1.000001


def match_process(presets: list[dict], process_name: str | None) -> dict | None:
    if not process_name:
        return None
    pn = process_name.lower()
    for p in presets:
        if p.get("process", "").lower() == pn:
            return p
    return None


def crop_roi(frame: np.ndarray, rect: list[float]) -> np.ndarray:
    """rect = [x, y, w, h]，归一化 0–1。返回该区域的原生分辨率裁剪。"""
    H, W = frame.shape[:2]
    x, y, w, h = rect
    x0, y0 = int(x * W), int(y * H)
    x1, y1 = int((x + w) * W), int((y + h) * H)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(W, x1), min(H, y1)
    if x1 <= x0 or y1 <= y0:
        return np.zeros((1, 1, 3), dtype=np.uint8)
    return frame[y0:y1, x0:x1]
