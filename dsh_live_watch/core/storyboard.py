"""storyboard.py — 常备故事板（numpy 拼图 + Pillow 烧格号/编码）。

关键点：
  - 采集流已经是格子尺寸时，put() 只做一次数组拷贝（不重采样）
  - 重合成是整张重画（8 格 blit 只有 1ms 量级，不值得做脏矩形）
  - 格号烧进像素：agent 说"第 5 格"时能直接对上，不用数格子
  - 输出 JPEG 而不是 PNG：实测同图 PNG 634KB / JPEG 184KB，上传成本差 3.4 倍
"""

from __future__ import annotations

import io
import threading
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .tokens import align_grid

BG = 18
SEAM = 1
BADGE_FG = (255, 235, 59)
BADGE_BG = (0, 0, 0)


def grid_for(cells: int) -> tuple[int, int]:
    """由格数推网格。

    优先"刚好装下"：cols×rows == cells 的布局（否则设 10 格会出现 12 个格子，
    事件里 filled 和用户预期对不上）。同分时选宽高比最接近 1.6 的横排。
    """
    cells = max(1, int(cells))
    cands = []
    for rows in range(1, 7):
        cols = int(np.ceil(cells / rows))
        if cols < 1:
            continue
        total = cols * rows
        if total >= cells:
            cands.append((total - cells, abs(cols / rows - 1.6), cols, rows))
    cands.sort()
    _, _, cols, rows = cands[0]
    return cols, rows


@dataclass
class Slot:
    index: int
    label: str
    seq: int = -1
    t_rel: float = -1.0
    cell: np.ndarray | None = None
    src: np.ndarray | None = None


@dataclass
class Stamper:
    cells: int = 8
    sheet_width: int = 1800
    src_w: int = 640
    src_h: int = 360
    cols: int = 0
    rows: int = 0
    cell_w: int = 0
    cell_h: int = 0
    width: int = 0
    height: int = 0
    tokens: int = 0
    slots: list = field(default_factory=list)
    _cursor: int = 0
    _stamps: int = 0
    _memcpy: int = 0
    _sheet: np.ndarray | None = None
    _font: ImageFont.ImageFont | None = None

    def __post_init__(self):
        self.cols, self.rows = grid_for(self.cells)
        nominal = ((self.sheet_width - (self.cols + 1) * SEAM) // self.cols) // 2 * 2
        lay = align_grid(self.cols, self.rows, nominal, seam=SEAM, aspect=self.src_h / self.src_w)
        self.cell_w, self.cell_h = lay["cell_w"], lay["cell_h"]
        self.width, self.height = lay["width"], lay["height"]
        self.tokens = lay["tokens"]
        n = self.cols * self.rows
        self.slots = [Slot(index=i, label=str(i + 1)) for i in range(n)]
        self._sheet = np.full((self.height, self.width, 3), BG, dtype=np.uint8)
        # 采集线程在 put/render，MCP 线程在 encode → 必须串行化，否则拿到新旧混排的帧
        self._lock = threading.RLock()
        size = max(12, int(self.cell_h / 12))
        try:
            self._font = ImageFont.load_default(size=size)
        except TypeError:
            self._font = ImageFont.load_default()

    @property
    def has_stamps(self) -> bool:
        return self._stamps > 0

    # ---------- 写格 ----------

    def put(self, frame: np.ndarray, seq: int, t_rel: float) -> int:
        with self._lock:
            slot = self.slots[self._cursor]
            if frame.shape[0] == self.cell_h and frame.shape[1] == self.cell_w:
                slot.cell = frame.copy()          # 纯拷贝路径
                self._memcpy += 1
            else:
                img = Image.fromarray(frame).resize((self.cell_w, self.cell_h), Image.BILINEAR)
                slot.cell = np.asarray(img, dtype=np.uint8)
            slot.seq, slot.t_rel = seq, t_rel
            self._stamps += 1
            self._cursor = (self._cursor + 1) % len(self.slots)
            return slot.index

    # ---------- 出图 ----------

    def _ordered_slots(self) -> list[Slot]:
        if self._stamps < len(self.slots):
            return self.slots
        return self.slots[self._cursor:] + self.slots[:self._cursor]

    def render(self) -> np.ndarray:
        with self._lock:
            sheet = np.full((self.height, self.width, 3), BG, dtype=np.uint8)
            cells = []
            for index, slot in enumerate(self._ordered_slots()):
                if slot.cell is None:
                    continue
                col, row = index % self.cols, index // self.cols
                x0 = SEAM + col * (self.cell_w + SEAM)
                y0 = SEAM + row * (self.cell_h + SEAM)
                sheet[y0:y0 + self.cell_h, x0:x0 + self.cell_w] = slot.cell
                cells.append((x0, y0, str(index + 1)))
            img = Image.fromarray(sheet)
            draw = ImageDraw.Draw(img)
            for x0, y0, label in cells:
                self._badge(draw, x0, y0, label)
            return np.asarray(img, dtype=np.uint8)

    def _badge(self, draw: ImageDraw.ImageDraw, x0: int, y0: int, label: str) -> None:
        if self._font is None:
            return
        pad = 3
        bbox = draw.textbbox((0, 0), label, font=self._font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.rectangle([x0, y0, x0 + tw + pad * 2, y0 + th + pad * 2], fill=BADGE_BG)
        draw.text((x0 + pad, y0 + pad - bbox[1]), label, fill=BADGE_FG, font=self._font)

    def encode(self, fmt: str = "JPEG", quality: int = 80) -> bytes:
        arr = self.render()
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, format=fmt, quality=quality, optimize=False)
        return buf.getvalue()

    # ---------- 元信息 ----------

    def layout(self) -> dict:
        return dict(cols=self.cols, rows=self.rows, cell_w=self.cell_w, cell_h=self.cell_h,
                    width=self.width, height=self.height, tokens=self.tokens, seam=SEAM)

    def manifest(self) -> dict:
        with self._lock:
            filled = [s for s in self.slots if s.cell is not None]
            times = sorted(s.t_rel for s in filled)
            span = (times[-1] - times[0]) if len(times) > 1 else 0.0
            return dict(
                **self.layout(),
                span_sec=round(span, 2),
                filled=len(filled),
                cells=[dict(label=str(index + 1), index=index, seq=s.seq,
                            t_rel=round(s.t_rel, 3) if s.t_rel >= 0 else None,
                            filled=s.cell is not None) for index, s in enumerate(self._ordered_slots())],
            )

    def stats(self) -> dict:
        return dict(stamps=self._stamps, memcpy=self._memcpy)
