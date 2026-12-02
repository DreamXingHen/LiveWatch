"""Observation records and the bounded live cache shared by the UI and MCP."""
from __future__ import annotations

from dataclasses import dataclass
import threading
import time


@dataclass(frozen=True)
class FrameRef:
    capture_id: str
    source: str
    frame_seq: int
    captured_at: float
    captured_monotonic_ns: int = 0


@dataclass(frozen=True)
class Observation:
    frame: FrameRef
    metadata: dict
    images: list[tuple[str, bytes]]
    request_id: str | None = None

    @property
    def event_id(self) -> str:
        return self.request_id or f"{self.frame.capture_id}:{self.frame.frame_seq}:{self.metadata['kind']}"

    def record(self) -> dict:
        return dict(self.metadata, event_id=self.event_id, capture_id=self.frame.capture_id,
                    source=self.frame.source, frame_seq=self.frame.frame_seq,
                    captured_at=self.frame.captured_at,
                    captured_monotonic_ns=self.frame.captured_monotonic_ns)


class EventState:
    """事件队列 + 长轮询等待。每个事件可以带多张 JPEG（故事板/证据图/ROI）。"""

    def __init__(self, max_events: int = 500, max_images: int = 8):
        self._lock = threading.Condition()
        self._events: list[dict] = []
        self._images: dict[int, list[tuple[str, bytes]]] = {}
        self._seq = 0
        self._max_events = max_events
        self._max_images = max_images
        self.started_at = time.time()

    # ---- 写 ----

    def push(self, ev: dict) -> dict:
        # 注意：**不能 pop**。调用方（pipeline）push 完还要用 ev 里的 images 做缩略图/
        # 小模型注解；早先 pop 掉导致 UI 缩略图、注解队列全空，而 MCP 侧看不出问题。
        images = list(ev.get("images") or [])
        if ev.get("image") is not None:
            images = [("storyboard", ev["image"])] + images
        rest = {k: v for k, v in ev.items() if k not in ("images", "image")}
        with self._lock:
            self._seq += 1
            rec = dict(seq=self._seq, at=time.strftime("%Y-%m-%dT%H:%M:%S"), **rest)
            rec["has_image"] = bool(images)
            self._events.append(rec)
            if len(self._events) > self._max_events:
                self._events.pop(0)
            if images:
                self._images[rec["seq"]] = images
                while len(self._images) > self._max_images:
                    self._images.pop(next(iter(self._images)))
            self._lock.notify_all()
            return dict(rec)

    def set_note(self, seq: int, note: str) -> bool:
        """小模型注解是异步补的：必须持锁改，否则会和 watch_events 的序列化撞车。"""
        with self._lock:
            for e in self._events:
                if e["seq"] == seq:
                    e["note"] = note
                    return True
        return False

    # ---- 读 ----

    def since(self, seq: int) -> list[dict]:
        with self._lock:
            return [dict(e) for e in self._events if e["seq"] > seq]

    def recent(self, n: int) -> list[dict]:
        with self._lock:
            return [dict(e) for e in self._events[-n:]]

    def wait(self, seq: int, wait_ms: int) -> list[dict]:
        with self._lock:
            self._lock.wait_for(lambda: self._seq > seq, timeout=max(0.0, wait_ms / 1000.0))
            return [dict(e) for e in self._events if e["seq"] > seq]

    def images(self, seq: int) -> list[tuple[str, bytes]]:
        with self._lock:
            return list(self._images.get(seq) or [])

    def images_for(self, event_id: str) -> list[tuple[str, bytes]]:
        with self._lock:
            for event in reversed(self._events):
                if event.get("event_id") == event_id:
                    return list(self._images.get(event["seq"]) or [])
            return []

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._events)
