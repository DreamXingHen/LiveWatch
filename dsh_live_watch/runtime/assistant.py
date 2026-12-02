"""Classify observations off the capture thread and publish decisions."""
from collections import deque
from dataclasses import asdict
import threading
import time

from ..core.events import EventState, Observation
from ..core.routing import Decision, ModelAssessment, RoutingPolicy
from .storage import Storage


class Assistant:
    def __init__(self, events: EventState, storage: Storage | None, model=None, on_error=None,
                 policy: RoutingPolicy | None = None):
        self.events = events
        self.storage = storage
        self.policy = policy or RoutingPolicy()
        self.model = model
        self.on_error = on_error
        self._condition = threading.Condition()
        self._publication = threading.Lock()
        self._queue: deque[Observation] = deque(maxlen=8)
        self._revision = 0
        self._stopped = False
        self._dropped = 0
        self._thread = threading.Thread(target=self._run, name="assistant", daemon=True)
        self._thread.start()

    @property
    def dropped(self) -> int:
        with self._condition:
            return self._dropped

    def submit(self, observation: Observation) -> None:
        with self._condition:
            if self._stopped:
                return
            if len(self._queue) == self._queue.maxlen:
                self._dropped += 1
            self._queue.append(observation)
            self._condition.notify()

    def set_model(self, model) -> None:
        with self._publication, self._condition:
            self.model = model
            self._revision += 1
            self._queue.clear()

    def discard_pending(self) -> None:
        with self._publication, self._condition:
            self._revision += 1
            self._queue.clear()

    def stop(self) -> None:
        with self._publication, self._condition:
            self._stopped = True
            self._queue.clear()
            self._condition.notify()

    def ask(self, observation: Observation) -> str:
        with self._publication:
            if self._stopped or self.storage is None:
                raise RuntimeError("助手待办不可用")
            self._publish(observation, Decision("deep", "deep", 10, reason="用户主动提问"), 0, [])
        return observation.event_id

    def _publish(self, observation: Observation, outcome: Decision, elapsed: int, rules: list[dict]) -> None:
        decision = asdict(outcome)
        record = observation.record()
        record["urgency"] = decision["route"]
        decision.update(model_ms=elapsed, rule_versions=[f"{r['id']}:{r['version']}" for r in rules])
        if self.storage:
            storyboard = next((img for label, img in observation.images if label == "storyboard"), None)
            self.storage.record(record, decision, storyboard=storyboard)
        self.events.push(dict(record | decision, images=observation.images))

    def _run(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._stopped or self._queue)
                if self._stopped:
                    return
                observation = self._queue.popleft()
                revision, model = self._revision, self.model
            try:
                started = time.monotonic()
                scope = (observation.metadata.get("process") or observation.frame.source).casefold()
                rules = self.storage.rules(scope)[:8] if self.storage and model else []
                feedback = self.storage.recent_feedback(scope) if self.storage and model else []
                result = model(observation, rules, feedback) if model else None
                if not isinstance(result, ModelAssessment):
                    result = None
                elapsed = round((time.monotonic() - started) * 1000)
                is_stale = (observation.frame.captured_monotonic_ns > 0 and
                            time.monotonic_ns() - observation.frame.captured_monotonic_ns > 25_000_000_000)
                with self._publication:
                    with self._condition:
                        if self._stopped or revision != self._revision:
                            continue
                    decision = (Decision("silent", reason="观测已过时") if is_stale
                                else self.policy.decide(observation, result))
                    self._publish(observation, decision, elapsed, rules)
            except Exception as exc:
                if self.on_error:
                    self.on_error(f"处理观测失败：{exc}", "error")
