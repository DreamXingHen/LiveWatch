"""MCP methods for consuming assistant work and reviewing the archive."""
import base64
import json
import math
import time


def _content(payload, images=()):
    return {"content": [
        {"type": "text", "text": json.dumps(payload, ensure_ascii=False)},
        *[{"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(img).decode("ascii")}
          for img in images],
    ]}


def _text(args, key, limit, *, empty=False):
    value = args.get(key, "" if empty else None)
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValueError(f"无效参数：{key}")
    return value


def _number(args, key, default, minimum, maximum, *, integer=False):
    value = args.get(key, default)
    if (type(value) not in ((int,) if integer else (int, float))
            or not minimum <= value <= maximum or not math.isfinite(value)):
        raise ValueError(f"无效参数：{key}")
    return value


class AssistantTools:
    def __init__(self, storage, events, review, enabled=lambda: True, on_result=None):
        self.storage = storage
        self.events = events
        self.review = review
        self.enabled = enabled
        self.on_result = on_result

    def call(self, name, args):
        try:
            if name == "watch_claim_task":
                return self._claim(args)
            if name == "watch_complete_task":
                task = _text(args, "taskId", 200)
                token = _text(args, "leaseToken", 50)
                status = _text(args, "status", 12)
                summary = _text(args, "summary", 3000, empty=True)
                result = self.storage.complete(task, token, status, summary)
                if result == "stored" and self.on_result:
                    self.on_result(task, status, summary)
                return _content({"ok": result is not None})
            if name == "watch_review":
                return self._review(args)
            if name == "watch_claim_voice":
                # Installed DSH bridges can still check for clips after LiveWatch is upgraded.
                return _content({"clipId": None, "localTranscription": True})
            if name == "watch_submit_voice":
                raise ValueError("语音片段由 LiveWatch 本地转录")
        except ValueError as error:
            return dict(_content({"status": "invalid_arguments", "message": str(error)}), isError=True)
        return None

    def _review(self, args):
        has_event = "eventId" in args
        if has_event == ("utcTime" in args):
            raise ValueError("提供 eventId 或 utcTime 其中之一")
        target = ({"event_id": _text(args, "eventId", 200)} if has_event
                  else {"utc_time": _text(args, "utcTime", 50)})
        offset = _number(args, "offsetSec", 0, -60, 60)
        count = _number(args, "count", 1, 1, 6, integer=True)
        metadata, images = self.review(**target, offset_sec=offset, count=count)
        return _content(metadata, images)

    def _claim(self, args):
        worker = _text(args, "workerId", 100)
        wait = _number(args, "waitMs", 0, 0, 25000, integer=True) / 1000
        end = time.monotonic() + wait
        cursor = self.events.seq
        while self.enabled():
            task = self.storage.claim(worker)
            if task:
                storyboard = task.pop("storyboard")
                if not storyboard:
                    images = self.events.images_for(task["event_id"])
                    storyboard = next((img for label, img in images if label == "storyboard"), None)
                return _content({"task": task}, [storyboard] if storyboard else [])
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            rows = self.events.wait(cursor, min(1000, int(remaining * 1000) + 1))
            if rows:
                cursor = rows[-1]["seq"]
        return _content({"task": None})


ASSISTANT_TOOL_DEFS = [
    dict(name="watch_review", description="按事件 ID 或带时区的时间回查本地录像，返回 JPEG 和实际时刻。",
         inputSchema=dict(type="object", properties={
             "eventId": {"type": "string"}, "utcTime": {"type": "string"},
             "offsetSec": {"type": "number", "minimum": -60, "maximum": 60},
             "count": {"type": "integer", "minimum": 1, "maximum": 6},
         })),
    dict(name="watch_claim_task", description="领取需要深入处理的待办，返回租约和可用故事板。",
         inputSchema=dict(type="object", required=["workerId"], properties={
             "workerId": {"type": "string"}, "waitMs": {"type": "integer", "minimum": 0, "maximum": 25000},
         })),
    dict(name="watch_complete_task", description="用当前任务租约回写分析结果。",
         inputSchema=dict(type="object", required=["taskId", "leaseToken", "status"], properties={
             "taskId": {"type": "string"}, "leaseToken": {"type": "string"},
             "status": {"type": "string", "enum": ["done", "failed"]}, "summary": {"type": "string"},
         })),
]
