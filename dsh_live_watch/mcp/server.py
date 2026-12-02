"""mcpserver.py — MCP Streamable HTTP 服务（纯标准库）。

为什么不装官方 mcp 包：本机 pip 装不了（解包 metadata 被拒），而协议已经用
Node 版实现跟 DSH 打通了，wire format 是确定的：

  POST /mcp  {jsonrpc,id,method,params}  →  {jsonrpc,id,result}
  notifications/* → 202 空响应
  initialize / tools/list / tools/call

**无状态**：不分配 session id。守护进程会重启，有状态时重启后所有 agent 都会收到
"unknown session"，而 MCP 客户端的重连只处理"连接掉了"，不处理"会话丢了"。
无状态的代价是失去 SSE 推送通道 —— 我们本来就只有长轮询，没有推送。
"""

from __future__ import annotations

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from ..core.events import EventState
from .assistant_tools import ASSISTANT_TOOL_DEFS

PROTOCOL_DEFAULT = "2025-06-18"
MAX_BODY_SIZE = 1_048_576


class McpHttpHandler(BaseHTTPRequestHandler):
    server_version = "dsh-live-watch/0.2"
    protocol_version = "HTTP/1.1"   # 保活：官方 SDK 会复用连接
    # 由 create_server 注入
    state: EventState = None
    describe = None
    latest_image = None
    guard = None
    on_request = None
    assistant_tools = None
    tool_defs: list[dict] = []

    # ---- 基础 ----

    def log_message(self, fmt, *args):  # 安静一点
        pass

    def _allow_loopback_request(self) -> bool:
        try:
            host = urlsplit("//" + self.headers.get("Host", ""))
            origin = self.headers.get("Origin")
            valid = (host.hostname in ("127.0.0.1", "localhost", "::1")
                     and host.port in (None, self.server.server_port)
                     and not any((host.username, host.password, host.path, host.query, host.fragment))
                     and (origin is None or origin.casefold() == f"http://{host.netloc.casefold()}"))
        except ValueError:
            valid = False
        if not valid:
            self._reject(403, {"error": "只接受本机 MCP 客户端"})
        return valid

    def _reject(self, code: int, payload: dict) -> None:
        # Winsock may reset the connection on close if the POST body is unread.
        # Drain small bodies within a fixed deadline before sending the rejection.
        self.close_connection = True
        if self.command == "POST":
            previous_timeout = self.connection.gettimeout()
            try:
                remaining = int(self.headers.get("content-length", 0))
                deadline = time.monotonic() + 0.25
                while 0 < remaining <= MAX_BODY_SIZE:
                    timeout = deadline - time.monotonic()
                    if timeout <= 0:
                        break
                    self.connection.settimeout(timeout)
                    chunk = self.rfile.read1(remaining)
                    if not chunk:
                        break
                    remaining -= len(chunk)
            except (ValueError, OSError):
                pass
            finally:
                self.connection.settimeout(previous_timeout)
        self._json(code, payload, extra_headers=[("connection", "close")])

    def _json(self, code: int, obj, extra_headers: list | None = None) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.send_header("cache-control", "no-store")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._allow_loopback_request():
            return
        if self.path.startswith("/health"):
            self._json(200, dict(ok=True, stateless=True, events=self.state.count, seq=self.state.seq))
            return
        # HTTP/1.1 保活下 405 没有 content-length，客户端会一直等到自己超时
        self._json(405, dict(error="use POST"), extra_headers=[("allow", "POST")])

    # ---- 主入口 ----

    def do_POST(self):
        if not self._allow_loopback_request():
            return
        if self.on_request:
            try:
                self.on_request()
            except Exception:
                pass
        if self.path.startswith("/mcp") and self.guard and not self.guard():
            self._reject(503, dict(jsonrpc="2.0", id=None,
                                   error=dict(code=-32000, message="MCP disabled from the panel")))
            return
        if not self.path.startswith("/mcp"):
            self._reject(404, dict(error="not found"))
            return
        if self.headers.get_content_type() != "application/json":
            self._reject(415, {"error": "请求需为 application/json"})
            return
        try:
            length = int(self.headers.get("content-length") or 0)
        except ValueError:
            length = -1
        if not 1 <= length <= MAX_BODY_SIZE:
            self.close_connection = True
            self._json(400, {"error": "无效的请求大小"})
            return
        self.connection.settimeout(5)
        try:
            raw = self.rfile.read(length)
        except (TimeoutError, OSError):
            self.close_connection = True
            return
        try:
            req = json.loads(raw or b"{}")
        except (UnicodeError, json.JSONDecodeError):
            self._json(400, dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="parse error")))
            return
        if not isinstance(req, dict):
            # JSON-RPC batch（数组）我们不支持，明确回错误而不是让连接被重置
            self._json(200, dict(jsonrpc="2.0", id=None,
                                 error=dict(code=-32600, message="batch requests are not supported")))
            return

        method = req.get("method") or ""
        rid = req.get("id")
        if not isinstance(method, str):
            self._json(200, dict(jsonrpc="2.0", id=rid,
                                 error=dict(code=-32600, message="invalid method")))
            return

        # 通知：按规范回 202，不返回 body
        if method.startswith("notifications/"):
            self.send_response(202)
            self.send_header("content-length", "0")
            self.end_headers()
            return

        # 任何 handler 异常都必须变成 JSON-RPC 错误：pythonw 下 socketserver 会把
        # 异常静默吞掉，客户端只看到连接被重置（RemoteDisconnected），无从排查。
        try:
            result = self._dispatch(method, req.get("params") or {})
        except Exception as e:
            self._json(200, dict(jsonrpc="2.0", id=rid,
                                 error=dict(code=-32603, message=f"{type(e).__name__}: {e}")))
            return
        if result is None:
            self._json(200, dict(jsonrpc="2.0", id=rid, error=dict(code=-32601, message=f"unknown method {method}")))
        else:
            self._json(200, dict(jsonrpc="2.0", id=rid, result=result))

    # ---- 方法分派 ----

    def _dispatch(self, method: str, params: dict):
        if method == "initialize":
            return dict(
                protocolVersion=params.get("protocolVersion") or PROTOCOL_DEFAULT,
                capabilities=dict(tools=dict(listChanged=False)),
                serverInfo=dict(name="dsh-live-watch", version="0.2.0"),
                instructions="watch_events 查询画面事件。支持任务工具时，宿主用 "
                             "watch_claim_task 领取已筛选的待办，用 watch_review 回查录像。",
            )
        if method == "ping":
            return dict()
        if method == "tools/list":
            return dict(tools=self.tool_defs)
        if method == "tools/call":
            return self._call_tool(params.get("name", ""), params.get("arguments") or {})
        if method == "resources/list":
            return dict(resources=[])
        if method == "prompts/list":
            return dict(prompts=[])
        return None

    def _call_tool(self, name: str, args: dict):
        if not isinstance(args, dict):
            args = {}

        def _int(v, default=0):
            try:
                return int(v)
            except (TypeError, ValueError):
                return default

        if name == "watch_status":
            return dict(content=[dict(type="text", text=json.dumps(self.describe(), ensure_ascii=False, indent=2))])

        if name == "watch_events":
            since_raw = args.get("sinceSeq")
            since = _int(since_raw, 0) if since_raw is not None else None
            wait_ms = max(0, min(_int(args.get("waitMs"), 0), 25000))
            limit = max(1, min(_int(args.get("limit"), 20), 200))
            max_images = max(0, min(_int(args.get("maxImages"), 2), 8))
            if since is not None and wait_ms > 0:
                out = self.state.wait(since, wait_ms)
            elif since is not None:
                out = self.state.since(since)
            else:
                out = self.state.recent(limit)
            out = out[:limit]
            # seq 必须是"这批事件里最大的那个"，用全局 seq 会让客户端跳过 limit 之后的事件
            cursor = out[-1]["seq"] if out else (since if since is not None else self.state.seq)
            payload = dict(seq=cursor, waitedMs=wait_ms, count=len(out),
                           event=out[-1] if out else None, events=out)
            content = [dict(type="text", text=json.dumps(payload, ensure_ascii=False, indent=2))]
            # 图片只挂最新一条事件，避免 agent 把旧事件的图当成 event 的图；总数有上限
            attached = 0
            if out and max_images:
                for label, img in self.state.images(out[-1]["seq"]):
                    if attached >= max_images:
                        break
                    content.append(dict(type="image", data=base64.b64encode(img).decode("ascii"),
                                        mimeType="image/jpeg"))
                    attached += 1
            return dict(content=content)

        if name == "watch_frame":
            img = self.latest_image() if self.latest_image else None
            if not img:
                return dict(content=[dict(type="text", text="还没有可用帧。")])
            return dict(content=[
                dict(type="image", data=base64.b64encode(img).decode("ascii"), mimeType="image/jpeg"),
            ])

        if self.assistant_tools:
            result = self.assistant_tools.call(name, args)
            if result is not None:
                return result
        return dict(content=[dict(type="text", text=f"unknown tool {name}")], isError=True)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # Windows 上 SO_REUSEADDR 允许两个进程绑同一端口（Unix 语义不同），
    # 结果是"看起来绑成功、请求却打到别人那儿"。这里显式关掉，端口被占就报错。
    allow_reuse_address = False


def create_server(host: str, port: int, state: EventState, describe, latest_image=None,
                  tool_defs=None, guard=None, on_request=None, assistant_tools=None):
    class Handler(McpHttpHandler):
        pass

    Handler.state = state
    Handler.describe = staticmethod(describe)
    Handler.latest_image = staticmethod(latest_image) if latest_image else None
    Handler.guard = staticmethod(guard) if guard else None
    Handler.on_request = staticmethod(on_request) if on_request else None
    Handler.assistant_tools = assistant_tools
    Handler.tool_defs = list(tool_defs or []) + (ASSISTANT_TOOL_DEFS if assistant_tools else [])
    return _Server((host, port), Handler)


TOOL_DEFS = [
    dict(
        name="watch_status",
        description="当前监听状态：是否在跑、源、事件数、最近事件、配置。只看不阻塞。",
        inputSchema=dict(type="object", properties={}),
    ),
    dict(
        name="watch_events",
        description=("取转接事件：每条带画面变化、重要度、以及事件那一刻的故事板图（image 块）。"
                     "waitMs>0 时长轮询（最长 25s）：有新事件立刻返回。"
                     "用于手动查看和诊断。自动处理应使用 watch_claim_task。"),
        inputSchema=dict(
            type="object",
            properties=dict(
                sinceSeq=dict(type="integer", minimum=0, description="只返回 seq 大于它的新事件"),
                waitMs=dict(type="integer", minimum=0, maximum=25000, description="长轮询毫秒，0=立即返回"),
                limit=dict(type="integer", minimum=1, maximum=200),
                maxImages=dict(type="integer", minimum=0, maximum=4, description="最多附几张图，默认 2"),
            ),
        ),
    ),
    dict(
        name="watch_frame",
        description="最新一张故事板（image 块）。",
        inputSchema=dict(type="object", properties={}),
    ),
]

