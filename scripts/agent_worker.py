"""Bridge the local MCP task queue to an explicitly configured agent command."""
import argparse
import json
import os
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from dsh_live_watch.runtime import spawn


class Client:
    def __init__(self, port):
        self.url = f"http://127.0.0.1:{port}/mcp"
        self.opener = build_opener(ProxyHandler({}))

    def call(self, name, **arguments):
        payload = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name=name, arguments=arguments))
        req = Request(self.url, data=json.dumps(payload).encode(), headers={"content-type": "application/json"})
        wait = arguments.get("waitMs", 0) / 1000
        with self.opener.open(req, timeout=wait + 12) as response:
            reply = json.load(response)
        result = reply.get("result")
        if not result or result.get("isError"):
            raise RuntimeError(f"{name} 调用失败")
        head, *images = result["content"]
        return json.loads(head["text"]), images


def process_next(client, worker, command, wait_ms):
    payload, images = client.call("watch_claim_task", workerId=worker, waitMs=wait_ms)
    task = payload["task"]
    if not task:
        return False

    message = dict(task=task, images=images, mcp_url=client.url)
    status, summary = "failed", "宿主没有返回有效结果"
    try:
        budget = min(100, task["lease_until"] - time.time() - 5)
        if budget <= 0:
            raise RuntimeError("任务租约即将失效")
        result = spawn.run(command, input_data=json.dumps(message, ensure_ascii=False).encode(), timeout=budget)
        if result.returncode == 0:
            reply = json.loads(result.stdout)
            if isinstance(reply, dict) and isinstance(reply.get("summary"), str) and reply["summary"].strip():
                status, summary = "done", reply["summary"].strip()[:3000]
    except (OSError, ValueError, subprocess.TimeoutExpired, RuntimeError) as exc:
        summary = f"宿主执行失败（{type(exc).__name__}）"

    for attempt in range(3):
        try:
            acknowledgement, _ = client.call("watch_complete_task", taskId=task["task_id"],
                                              leaseToken=task["lease_token"], status=status, summary=summary)
            if not acknowledgement["ok"]:
                raise RuntimeError("任务已过期，结果未提交")
            return True
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(0.3 * (attempt + 1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    command = options.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        parser.error("请在 -- 后指定 agent 宿主命令")
    if not 1 <= options.port <= 65535:
        parser.error("端口超出范围")
    client = Client(options.port)
    worker = f"local-worker-{os.getpid()}"
    try:
        while True:
            try:
                process_next(client, worker, command, 0 if options.once else 25000)
            except (URLError, TimeoutError, RuntimeError, ValueError) as exc:
                print(str(exc), file=sys.stderr)
                if options.once:
                    return 1
                time.sleep(2)
            if options.once:
                return 0
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
