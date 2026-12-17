"""Validate small-model output and decide when the assistant should respond."""
from collections import deque
from dataclasses import dataclass
import time

from .events import Observation


@dataclass(frozen=True)
class ModelAssessment:
    action: str
    salience: int
    summary: str
    reason: str
    category: str

    @classmethod
    def parse(cls, value: object):
        if not isinstance(value, dict):
            return None
        action, score = value.get("action"), value.get("salience")
        summary, reason, category = (value.get(k) for k in ("summary", "reason", "category"))
        if (action not in ("silent", "fast", "deep") or type(score) is not int
                or not 0 <= score <= 10 or not isinstance(summary, str)
                or not isinstance(reason, str) or category not in ("error", "success", "other")):
            return None
        return cls(action, score, summary.strip()[:180], reason.strip()[:180], category)


@dataclass(frozen=True)
class Decision:
    route: str
    candidate: str = "silent"
    salience: int = 0
    summary: str = ""
    reason: str = ""
    reply: str = ""


REPLIES = {"error": "画面里出现了一个错误提示。", "success": "画面里出现了成功提示。"}


class RoutingPolicy:
    def __init__(self):
        self.mode = "auto"
        self._recent: dict[tuple[str, str], float] = {}
        self._deep: deque[float] = deque()

    def decide(self, observation: Observation, result: ModelAssessment | None,
               *, now: float | None = None) -> Decision:
        if result is None:
            return Decision("silent", reason="小模型未启用或暂不可用")
        now = time.monotonic() if now is None else now
        self._recent = {k: ts for k, ts in self._recent.items() if now - ts < 30}
        while self._deep and now - self._deep[0] >= 60:
            self._deep.popleft()

        key = (observation.metadata.get("process") or observation.frame.source, result.category)
        route, reason = result.action, result.reason
        if self.mode == "quiet":
            return Decision("silent", result.action, result.salience, result.summary, "只响应主动提问")
        if self.mode == "local" and route == "deep":
            route, reason = ("fast", "本地陪伴") if result.salience >= 7 else ("silent", "未达到提示阈值")
        if route == "deep" and result.salience < 7:
            route, reason = "silent", "未达到深入处理阈值"
        elif route == "fast" and (result.salience < 5 or (result.category not in REPLIES and not (self.mode == "local" and result.summary and result.salience >= 7))):
            route, reason = "silent", "没有适用的本地提示"
        if route != "silent" and key in self._recent:
            route, reason = "silent", "同类事件仍在冷却"
        if route == "deep" and len(self._deep) >= 2:
            route, reason = "silent", "已达到每分钟唤醒上限"
        if route != "silent":
            self._recent[key] = now
        if route == "deep":
            self._deep.append(now)
        return Decision(route, result.action, result.salience, result.summary, reason,
                        (result.summary[:36] if self.mode == "local" and result.summary else REPLIES[result.category])
                        if route == "fast" else "")
