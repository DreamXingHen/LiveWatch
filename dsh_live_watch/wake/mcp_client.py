# -*- coding: utf-8 -*-
"""极简 MCP 客户端（streamable-http）。

只做桥接需要的事：initialize → tools/call。不引第三方库，用 urllib 就够。

livewatch 的 MCP 服务是无状态的：每次 POST 带同一个 Accept 头即可，不回 session id。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

__all__ = ["McpHttpClient", "McpError"]


class McpError(RuntimeError):
    """MCP 调用失败：连不上、JSON-RPC error、结果里 isError。"""


class McpHttpClient:
    def __init__(self, url, *, timeout=30.0, headers=None):
        self.url = url
        self.timeout = timeout
        self._headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if headers:
            self._headers.update(headers)
        self._next_id = 0
        self.server_info = {}

    def _post(self, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.url, data=data, headers=self._headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:300]
            raise McpError(f"MCP HTTP {error.code}: {detail}") from error
        except (urllib.error.URLError, OSError) as error:
            raise McpError(f"MCP 连不上 {self.url}：{error}") from error
        if not body.strip():
            return {}
        try:
            return json.loads(body)
        except json.JSONDecodeError as error:
            raise McpError(f"MCP 返回非 JSON：{body[:200]}") from error

    def call(self, method, params=None):
        self._next_id += 1
        message = self._post({"jsonrpc": "2.0", "id": self._next_id,
                              "method": method, "params": params or {}})
        if "error" in message:
            error = message["error"] or {}
            raise McpError(f"{method} 失败：{error.get('message') or error}")
        return message.get("result") or {}

    def initialize(self):
        result = self.call("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "dsh-live-watch-bridge", "version": "0.1.0"},
        })
        self.server_info = result.get("serverInfo") or {}
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except McpError:
            pass
        return result

    def call_tool(self, name, arguments=None):
        """调工具，返回 (文本, 图片字节列表)。"""
        result = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        texts, images = [], []
        for block in result.get("content") or []:
            kind = block.get("type")
            if kind == "text":
                texts.append(block.get("text") or "")
            elif kind == "image":
                try:
                    import base64
                    images.append(base64.b64decode(block.get("data") or ""))
                except Exception:
                    continue
        if result.get("isError"):
            raise McpError("；".join(texts) or f"{name} 返回 isError")
        return "\n".join(texts), images
