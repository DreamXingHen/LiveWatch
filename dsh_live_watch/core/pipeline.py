"""Detect screen changes and build the storyboard and evidence images."""
from __future__ import annotations

import time

import numpy as np
from PIL import Image

from ..config import Settings
from .presets import crop_roi, match_process, valid_rect
from .gate import Gate
from .storyboard import Stamper


def _jpeg(arr: np.ndarray, quality: int = 82) -> bytes:
    import io
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue()


def _downscale_max(arr: np.ndarray, max_w: int = 1920) -> np.ndarray:
    h, w = arr.shape[:2]
    if w <= max_w:
        return arr
    nh = int(h * max_w / w)
    return np.asarray(Image.fromarray(arr).resize((max_w, nh), Image.BILINEAR), dtype=np.uint8)


class Pipeline:
    def __init__(self, settings: Settings, presets=None, foreground=None,
                 capture_size: tuple[int, int] | None = None):
        self.s = settings
        self.presets = presets or []
        self.foreground = foreground or (lambda: None)
        self.capture_size = capture_size or settings.capture_size
        width, height = self.capture_size
        self.gate = Gate(width, height, min_abs=settings.gate_min_abs, k=settings.gate_k)
        self.stamper = Stamper(cells=settings.cells, sheet_width=settings.sheet_width,
                               src_w=width, src_h=height)
        self.paused = False
        self._reset_gate = False
        self._last_heartbeat = float("-inf")
        self._last_overview = 0.0
        self._events = 0
        self._frames = 0
        self._ms = dict(gate=0.0, stamp=0.0, png=0.0)

    # ---------- 事件 ----------

    def _make_event(self, g: dict, frame: np.ndarray, seq: int, t_rel: float,
                    process: str | None, preset: dict | None, kind: str) -> dict:
        manifest = self.stamper.manifest()
        images = [("storyboard", self.stamper.encode("JPEG", 82)),
                  ("evidence", _jpeg(_downscale_max(frame, 1920)))]

        rois: list[str] = []
        if preset:
            for roi in preset.get("roi") or []:
                rect = roi.get("rect") if isinstance(roi, dict) else None
                if not valid_rect(rect):
                    continue      # 手写 preset 少写/写错 rect 不该炸掉采集线程
                name = roi.get("name", "?")
                images.append((f"roi:{name}", _jpeg(crop_roi(frame, rect))))
                rois.append(name)

        return dict(
            kind=kind,
            label="定期概览" if kind == "overview" else "画面明显变化",
            urgency="silent",
            gate_salience=max(1, min(10, round(g["score"] / 6))),
            score=g["score"], ratio=g["ratio"], regions=g["regions"],
            t_rel=round(t_rel, 3), frame_seq=seq,
            span_sec=manifest["span_sec"], cells=manifest["filled"], tokens=manifest["tokens"],
            timeline=[dict(cell=c["label"], t=c["t_rel"]) for c in manifest["cells"] if c["filled"]],
            process=process, preset=(preset.get("game") or preset.get("process")) if preset else None,
            rois=rois, images=images,
        )

    # ---------- 主入口 ----------

    def ingest(self, frame: np.ndarray, seq: int, t_rel: float) -> dict | None:
        if self.paused:
            return None
        if self._reset_gate:
            self.gate.reset()
            self._reset_gate = False
        self._frames += 1

        started = time.perf_counter()
        score = self.gate.step(frame, t_rel)
        self._ms["gate"] += (time.perf_counter() - started) * 1000
        heartbeat = t_rel - self._last_heartbeat >= self.s.heartbeat_sec
        interval = self.s.wake_interval_sec or (15 if self.s.vlm_enabled else 0)
        overview = bool(interval and t_rel - self._last_overview >= interval)
        if score["verdict"] == "spike" or heartbeat or overview:
            started = time.perf_counter()
            self.stamper.put(frame, seq=seq, t_rel=t_rel)
            if heartbeat:
                self._last_heartbeat = t_rel
            self._ms["stamp"] += (time.perf_counter() - started) * 1000
        if not score.get("emit") and not overview:
            return None

        self._last_overview = t_rel
        process = self.foreground()
        preset = match_process(self.presets, process)
        started = time.perf_counter()
        event = self._make_event(score, frame, seq, t_rel, process, preset,
                                 "change" if score.get("emit") else "overview")
        self._ms["png"] += (time.perf_counter() - started) * 1000
        self._events += 1
        return event

    def set_paused(self, value: bool) -> None:
        self._reset_gate = True
        self.paused = bool(value)

    def stats_snapshot(self) -> dict:
        f = max(1, self._frames)
        return dict(events=self._events, frames=self._frames, paused=self.paused,
                    stamps=self.stamper.stats()["stamps"],
                    gate_ms=round(self._ms["gate"] / f, 2),
                    stamp_ms=round(self._ms["stamp"] / f, 2),
                    png_ms=round(self._ms["png"] / max(1, self._events), 2))

    def layout(self) -> dict:
        return self.stamper.layout()

    def latest_frame(self) -> bytes:
        # 一格都没盖章时不要返回一张纯背景图冒充"当前画面"
        if not self.stamper.has_stamps:
            return b""
        return self.stamper.encode("JPEG", 82)
