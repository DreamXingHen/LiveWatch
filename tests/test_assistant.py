from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest

from dsh_live_watch.core.events import EventState, FrameRef, Observation
from dsh_live_watch.core.routing import ModelAssessment, RoutingPolicy
from dsh_live_watch.runtime.assistant import Assistant
from dsh_live_watch.runtime.storage import Storage


def observation(seq, application="editor.exe"):
    ref = FrameRef("test-capture", "desktop", seq, time.time())
    return Observation(ref, {"kind": "change", "label": "画面变化", "process": application},
                       [("storyboard", b"jpeg")])


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "events.sqlite3"
        self.storage = Storage(self.path)
        self.events = EventState()

    def test_only_deep_events_create_agent_work(self):
        answers = iter([
            ModelAssessment("silent", 2, "切换窗口", "普通操作", "other"),
            ModelAssessment("fast", 6, "出现成功标志", "可确认", "success"),
            ModelAssessment("deep", 9, "构建失败", "需要回查", "error"),
            ModelAssessment("deep", 9, "构建失败", "重复", "error"),
        ])
        assistant = Assistant(self.events, self.storage, lambda *_: next(answers))
        self.addCleanup(assistant.stop)
        for seq in range(4):
            assistant.submit(observation(seq))
        rows = self.events.wait(3, 3000)
        self.assertTrue(rows)
        self.assertEqual([r["route"] for r in self.events.recent(4)],
                         ["silent", "fast", "deep", "silent"])
        self.assertTrue(self.events.recent(4)[1]["reply"])
        task = self.storage.claim("worker-1")
        self.assertEqual(task["event_id"], observation(2).event_id)
        self.assertIsNone(self.storage.claim("worker-2"))

    def test_late_model_result_is_discarded_after_disable(self):
        entered = threading.Event()
        release = threading.Event()

        def model(*_):
            entered.set()
            release.wait(2)
            return ModelAssessment("deep", 9, "构建失败", "需要检查", "error")

        assistant = Assistant(self.events, self.storage, model)
        self.addCleanup(assistant.stop)
        self.addCleanup(release.set)
        assistant.submit(observation(0))
        self.assertTrue(entered.wait(1))
        assistant.set_model(None)
        release.set()
        assistant.submit(observation(1))
        self.assertTrue(self.events.wait(0, 2000))
        self.assertEqual(self.events.recent(1)[0]["event_id"], observation(1).event_id)
        self.assertIsNone(self.storage.claim("worker"))

    def test_task_lease_is_exclusive_and_completion_can_be_retried(self):
        item = observation(1)
        with self.storage.connection() as _:
            pass
        self.storage.record(item.record(), {"route": "deep"})
        task = self.storage.claim("worker", now=100)
        self.assertIsNone(self.storage.claim("other", now=101))
        retry = self.storage.claim("other", now=221)
        self.assertEqual(retry["event_id"], task["event_id"])
        self.assertNotEqual(task["lease_token"], retry["lease_token"])
        self.assertFalse(self.storage.complete(task["event_id"], task["lease_token"], "done", "old", now=222))
        store = Storage(self.path)
        for _ in range(2):
            self.assertTrue(store.complete(retry["event_id"], retry["lease_token"], "done", "fixed", now=222))
        self.assertEqual(store.event(item.event_id)["agent_result"], "fixed")

    def test_rule_is_persisted_and_can_restore_previous_version(self):
        self.storage.record(observation(3).record(), {"route": "silent", "summary": "构建失败"})
        self.storage.feedback(observation(3).event_id, "missed")
        first = self.storage.save_rule("editor.exe", "构建失败值得检查")
        self.storage.save_rule("editor.exe", "只关注测试报错", rule_id=first["id"])
        store = Storage(self.path)
        self.assertEqual(store.rules("editor.exe")[0]["text"], "只关注测试报错")
        self.assertEqual(store.event(observation(3).event_id)["feedback"], "missed")
        self.assertEqual(store.recent_feedback("editor.exe"), [{"feedback": "missed", "summary": "构建失败"}])
        self.assertEqual(store.recent_feedback("game.exe"), [])
        store.restore_rule(first["id"], first["version"])
        self.assertEqual(store.rules("editor.exe")[0]["text"], "构建失败值得检查")
        self.assertEqual(store.rules("game.exe"), [])

    def test_explicit_question_can_run_without_small_model_and_does_not_deduplicate(self):
        assistant = Assistant(self.events, self.storage)
        self.addCleanup(assistant.stop)
        original = observation(3)
        for task_id in ("one", "two"):
            item = Observation(original.frame, {"kind": "question", "question": "刚才怎么了"},
                               original.images, request_id=task_id)
            self.assertEqual(assistant.ask(item), task_id)
        task = self.storage.claim("worker")
        self.assertEqual(task["event"]["question"], "刚才怎么了")
        self.assertEqual(task["task_id"], "one")
        self.assertEqual(self.storage.claim("worker")["task_id"], "two")

    def test_budget_counts_distinct_events_and_recovers(self):
        policy = RoutingPolicy()
        model = ModelAssessment("deep", 10, "需要核实", "高重要度", "error")
        lanes = [policy.decide(observation(i, app), model, now=now).route
                 for i, (app, now) in enumerate([("a", 0), ("b", 1), ("c", 2), ("c", 61)])]
        self.assertEqual(lanes, ["deep", "deep", "silent", "deep"])


if __name__ == "__main__":
    unittest.main()
