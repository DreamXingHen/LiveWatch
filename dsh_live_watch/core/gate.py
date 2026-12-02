"""gate.py — 确定性门控（numpy 版）。

一条链：整帧 → 64×36 块均值（RGB→HSV）→ 与上一帧加权差 → 在线基线判尖峰。

**必须用向量化**：CPython 的逐像素循环在 439×246@10fps 下要 20–50ms/帧，
numpy 版本只要 ~0.2ms。这不是风格问题，是能不能跑的问题。

两个从 dsh-video-storyboard 抄来的关键细节：
  1. 色相是环形的：0° 和 359° 只差 1°，直接相减会算成 359
  2. 低饱和像素的色相没有意义：近灰像素的色相会被噪声甩到色环另一端，
     用两帧中较低的饱和度给色相项降权，否则"画面没变"会被记成一次巨大变化
"""

from __future__ import annotations

from collections import deque

import numpy as np

GATE_W, GATE_H = 64, 36
MERGE_WINDOW = 0.45   # 秒；窗口内的连续变化合并成一次事件，避免一次切窗口出好几条


def _rgb_to_hsv(rgb: np.ndarray) -> np.ndarray:
    """rgb: (..., 3) float32 0-255 → hsv 各通道归一到 0-255（H 由角度缩放）。"""
    r, g, b = rgb[..., 0] / 255.0, rgb[..., 1] / 255.0, rgb[..., 2] / 255.0
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    d = mx - mn

    h = np.zeros_like(mx)
    nz = d != 0
    # 三段互斥，用 where 逐段覆盖
    with np.errstate(divide="ignore", invalid="ignore"):
        rm = nz & (mx == r)
        gm = nz & (mx == g) & ~rm
        bm = nz & ~rm & ~gm
        h[rm] = (((g - b) / d)[rm] % 6.0)
        h[gm] = ((b - r) / d)[gm] + 2.0
        h[bm] = ((r - g) / d)[bm] + 4.0
    h = np.where(h < 0, h + 360.0, h) * 60.0
    h = np.where(h < 0, h + 360.0, h)

    s = np.where(mx == 0, 0.0, d / np.where(mx == 0, 1.0, mx))
    return np.stack([h / 360.0 * 255.0, s * 255.0, mx * 255.0], axis=-1).astype(np.float32)


class Gate:
    """在线门控。step() 返回 {'score','regions','verdict','ratio'}。"""

    def __init__(self, width: int, height: int, window: int = 24, min_abs: float = 5.0, k: float = 3.2):
        self.width, self.height = width, height
        self.window, self.min_abs, self.k = window, min_abs, k
        self.prev_hsv: np.ndarray | None = None
        self.scores: list[float] = []
        self.events: deque = deque(maxlen=64)
        self.frames = 0
        self._last_spike_at = -1e9

        # 块边界（允许非整数比：采集尺寸可能来自 token 对齐，如 439×246）
        xs = np.linspace(0, width, GATE_W + 1).astype(np.int32)
        ys = np.linspace(0, height, GATE_H + 1).astype(np.int32)
        for i in range(GATE_W):
            if xs[i + 1] <= xs[i]:
                xs[i + 1] = min(width, xs[i] + 1)
        for i in range(GATE_H):
            if ys[i + 1] <= ys[i]:
                ys[i + 1] = min(height, ys[i] + 1)
        self.xs, self.ys = xs, ys
        self._slices = [
            (slice(int(ys[gy]), int(ys[gy + 1])), slice(int(xs[gx]), int(xs[gx + 1])))
            for gy in range(GATE_H) for gx in range(GATE_W)
        ]

    # ---------- 内部 ----------

    def _downscale(self, frame: np.ndarray) -> np.ndarray:
        """(H,W,3) uint8 → (36,64,3) float32 块均值。

        快路径：尺寸能被 64×36 整除时，一次 reshape+mean 搞定（O(1) 次 numpy 调用）。
        慢路径：非整数比（如 439×246）用逐块均值。
        """
        h, w = frame.shape[:2]
        if h % GATE_H == 0 and w % GATE_W == 0:
            by, bx = h // GATE_H, w // GATE_W
            # 两次单轴 sum 比一次多轴 mean 快 4 倍（实测 11.5ms → 2.6ms）
            s = frame.reshape(GATE_H, by, GATE_W, bx, 3).sum(1).sum(2)
            return (s * (1.0 / (by * bx))).astype(np.float32)
        cells = np.empty((GATE_H * GATE_W, 3), dtype=np.float32)
        f = frame.astype(np.float32)
        for i, (sy, sx) in enumerate(self._slices):
            cells[i] = f[sy, sx].reshape(-1, 3).mean(axis=0)
        return cells.reshape(GATE_H, GATE_W, 3)

    def _baseline(self) -> float:
        if not self.scores:
            return 0.2
        return max(0.2, float(np.median(self.scores)))

    # ---------- 对外 ----------

    def step(self, frame: np.ndarray, t_rel: float) -> dict:
        self.frames += 1
        hsv = _rgb_to_hsv(self._downscale(frame))

        score = 0.0
        regions = [0.0] * 9
        if self.prev_hsv is not None:
            dh = np.abs(hsv[..., 0] - self.prev_hsv[..., 0])
            hue_diff = np.minimum(dh, 255.0 - dh)
            hue_w = np.minimum(hsv[..., 1], self.prev_hsv[..., 1]) / 255.0
            d = (hue_diff * hue_w
                 + np.abs(hsv[..., 1] - self.prev_hsv[..., 1])
                 + np.abs(hsv[..., 2] - self.prev_hsv[..., 2])) / 3.0
            score = float(d.mean())
            # 3×3 区域分：屏幕场景里"哪里变了"比"变了多少"信息量大
            # 用等分边界而不是硬编码 12/21，否则最右一列永远不进统计
            ys = [round(i * GATE_H / 3) for i in range(4)]
            xs = [round(i * GATE_W / 3) for i in range(4)]
            for ry in range(3):
                for rx in range(3):
                    blk = d[ys[ry]:ys[ry + 1], xs[rx]:xs[rx + 1]]
                    regions[ry * 3 + rx] = round(float(blk.mean()), 2) if blk.size else 0.0
        self.prev_hsv = hsv

        verdict, ratio, emit = "same", 0.0, False
        if score > 0:
            base = self._baseline()
            need = max(self.min_abs, base * self.k)
            ratio = round(score / base, 2) if base > 0 else 0.0
            if score > need:
                verdict = "spike"
                # 0.45s 内的连续变化算同一次事件，只更新不重复产出
                if t_rel - self._last_spike_at >= MERGE_WINDOW:
                    self._last_spike_at = t_rel
                    emit = True
                    self.events.append(dict(t_rel=round(t_rel, 3), type="spike",
                                            score=round(score, 2), ratio=ratio, regions=regions))
                elif self.events:
                    last = self.events[-1]
                    if score > last["score"]:
                        last.update(score=round(score, 2), t_rel=round(t_rel, 3), regions=regions)

        self.scores.append(score)
        if len(self.scores) > self.window:
            self.scores.pop(0)

        return dict(score=round(score, 2), regions=regions, verdict=verdict,
                    ratio=ratio, emit=emit)

    def reset(self) -> None:
        self.prev_hsv = None
        self.scores.clear()
