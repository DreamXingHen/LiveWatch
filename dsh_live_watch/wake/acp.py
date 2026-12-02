"""ACP（Agent Client Protocol）客户端：把"软件主动叫 agent"这件事做成一个可复用的接口。

为什么自己写而不引第三方库：ACP 的线上协议就是「一行一条 JSON-RPC」，需要的只有
initialize / session/new / session/prompt / session/cancel / session/close 五个方法，
自己实现比引入依赖更适合这个便携包。

协议事实（已在 DSH 上实测）：

* 传输：stdio，**NDJSON**（一行一个 JSON 对象，无 Content-Length 头）。
* initialize 回包给出 Agent 能力，例如 DSH：
  ``promptCapabilities.image = false`` —— **prompt 里不能带图**，只能给文本。
  需要让 agent 看图时，把图片**落盘**并给它绝对路径，让它用自己的读文件工具。
* ``session/update`` 是**通知**（无 id），流式文本在
  ``params.update.sessionUpdate == "agent_message_chunk"``。
* ``session/new`` 的 ``additionalDirectories`` 在 DSH 上**不支持**；
  ``mcpServers``（http）支持，可把本软件的 ``watch_*`` 工具挂进那个 session。
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time

__all__ = ["AcpClient", "AcpError", "PROTOCOL_VERSION"]

PROTOCOL_VERSION = 1

# 读线程遇到 EOF 时写进待决请求的哨兵：用来区分"agent 拒绝/报错"与"进程没了"。
_EOF = object()


class AcpError(RuntimeError):
    """ACP 层错误：握手失败、agent 返回 JSON-RPC error、超时等。"""


class AcpClient:
    """一条到 ACP agent 的长连接，可反复开 session / 发 prompt。

    典型用法（桥接进程里常驻一个实例）::

        client = AcpClient(command)
        client.start()
        sid = client.new_session(cwd, mcp_servers=[...])["sessionId"]
        client.prompt(sid, "画面里发生了什么？", on_chunk=print)
        # /new：
        client.new_session(cwd, mcp_servers=[...])
    """

    def __init__(self, command, *, env=None, cwd=None, log=None):
        self.command = command
        self._env = dict(os.environ if env is None else env)
        self._cwd = cwd
        self._log = log or (lambda msg: None)
        self._proc = None
        self._next_id = 0
        self._lock = threading.Lock()
        self._pending = {}
        self._stderr_tail = []
        self._reader = None
        self._closed = False
        self.agent_info = None
        self.capabilities = {}

    # ---- 生命周期 ----

    def start(self, timeout=45):
        """启动 agent 进程并完成 initialize，返回 agent 的能力描述。"""
        if self._proc is not None:
            raise AcpError("已经开始过了；要重启请先 close()")
        self._proc = self._spawn()
        self._reader = threading.Thread(target=self._read_loop, name="acp-reader", daemon=True)
        self._reader.start()
        result = self._request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "clientCapabilities": {},
            "clientInfo": {"name": "dsh-live-watch", "version": "0.1.0"},
        }, timeout=timeout)
        self.agent_info = result.get("agentInfo") or {}
        self.capabilities = result.get("agentCapabilities") or {}
        self._log(f"ACP 已连接：{self.agent_info.get('name')} {self.agent_info.get('version')}")
        return result

    def close(self):
        """关掉 session 与进程。可重复调用。"""
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    # ---- 会话 ----

    def new_session(self, cwd, mcp_servers=None, timeout=60):
        """开一个新 session（也就是 GOAL 里的 ``/new``）。返回原始 result。"""
        params = {"cwd": str(cwd), "mcpServers": list(mcp_servers or [])}
        return self._request("session/new", params, timeout=timeout)

    def prompt(self, session_id, text, on_chunk=None, timeout=180):
        """发一条文本 prompt，流式回调增量文本，返回整体 result。"""
        def handle(update):
            if update.get("sessionUpdate") != "agent_message_chunk":
                return
            content = update.get("content") or {}
            if content.get("type") == "text" and on_chunk is not None:
                text_piece = content.get("text") or ""
                if text_piece:
                    on_chunk(text_piece)

        self._on_update = handle if session_id else None
        try:
            return self._request("session/prompt", {
                "sessionId": session_id,
                "prompt": [{"type": "text", "text": text}],
            }, timeout=timeout)
        finally:
            self._on_update = None

    def cancel(self, session_id, timeout=15):
        """请求 agent 停止当前 turn（通知，无回复）。"""
        self._send({"jsonrpc": "2.0", "method": "session/cancel",
                    "params": {"sessionId": session_id}})

    def close_session(self, session_id, timeout=30):
        return self._request("session/close", {"sessionId": session_id}, timeout=timeout)

    def set_config_option(self, session_id, config_id, value, timeout=30):
        """切换 session 的配置项（`model` / `reasoning_effort`）。

        ACP 的取值是字符串：模型用 JSON 编码的 `["provider","model"]`。
        """
        return self._request("session/set_config_option",
                             {"sessionId": session_id, "configId": config_id, "value": value},
                             timeout=timeout)

    # ---- 内部 ----

    _on_update = None

    @property
    def stderr_tail(self):
        """agent 进程 stderr 的最近若干行，用于排障。"""
        return list(self._stderr_tail)

    def _spawn(self):
        cmd = self.command
        argv = list(cmd) if isinstance(cmd, (list, tuple)) else [cmd]
        # Windows 上 .cmd/.bat 必须经 cmd.exe 才能启动。
        if os.name == "nt" and argv[0].lower().endswith((".cmd", ".bat")):
            argv = ["cmd.exe", "/c", *argv]
        try:
            proc = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=self._env, cwd=self._cwd, text=True, encoding="utf-8",
                errors="replace", bufsize=1,
            )
        except OSError as error:
            raise AcpError(f"启动 ACP agent 失败：{error}") from error
        threading.Thread(target=self._drain_stderr, args=(proc,), name="acp-stderr",
                         daemon=True).start()
        return proc

    def _drain_stderr(self, proc):
        for line in proc.stderr:
            self._stderr_tail.append(line.rstrip("\n"))
            del self._stderr_tail[:-40]

    def _send(self, obj):
        if self._proc is None or self._proc.stdin is None:
            raise AcpError("agent 未启动")
        try:
            self._proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
        except (BrokenPipeError, ValueError) as error:
            raise AcpError(f"写入 agent 失败：{error}") from error

    def _request(self, method, params, timeout=60):
        with self._lock:
            self._next_id += 1
            req_id = self._next_id
            slot = {"event": threading.Event(), "message": None}
            self._pending[req_id] = slot
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        if not slot["event"].wait(timeout):
            self._pending.pop(req_id, None)
            raise AcpError(f"{method} 超时（{timeout}s）；agent stderr 尾部：{self._stderr_tail[-5:]}")
        self._pending.pop(req_id, None)
        message = slot["message"] or {}
        if message.get(_EOF):
            raise AcpError(f"{method} 未得到回复：agent 进程已退出。stderr 尾部：{self._stderr_tail[-8:]}")
        if "error" in message:
            error = message["error"] or {}
            raise AcpError(f"{method} 失败：{error.get('message') or error}")
        return message.get("result") or {}

    def _read_loop(self):
        proc = self._proc
        try:
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    self._log(f"ACP 非 JSON 输出：{line[:200]}")
                    continue
                if "id" in message and ("result" in message or "error" in message):
                    slot = self._pending.get(message["id"])
                    if slot is not None:
                        slot["message"] = message
                        slot["event"].set()
                    continue
                method = message.get("method")
                if method == "session/update":
                    update = (message.get("params") or {}).get("update") or {}
                    handler = self._on_update
                    if handler is not None:
                        try:
                            handler(update)
                        except Exception as error:  # 回调不能拖垮读线程
                            self._log(f"update 回调异常：{error}")
                elif method in ("session/request_permission", "fs/read_text_file"):
                    # agent 反过来请求客户端做事：本实现不做任何事，直接拒绝，
                    # 否则 agent 会一直等。带 id 的请求必须回复。
                    if "id" in message:
                        self._send({"jsonrpc": "2.0", "id": message["id"],
                                    "error": {"code": -32601,
                                              "message": f"client does not support {method}"}})
        except Exception as error:
            if not self._closed:
                self._log(f"ACP 读线程结束：{error}")
        finally:
            for slot in list(self._pending.values()):
                slot["message"] = {_EOF: True}
                slot["event"].set()
