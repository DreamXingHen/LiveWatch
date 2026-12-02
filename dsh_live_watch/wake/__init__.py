"""主动唤醒层：让 livewatch 自己去叫 agent，而不是等 agent 来轮询。

当前只实现 ACP 通道（跨 agent 的开放协议，DSH / Gemini CLI / Cursor / Copilot /
Claude Code / Codex 等都有实现）。后续可在此加 CLI 兜底实现。
"""
from __future__ import annotations

from .acp import AcpClient, AcpError

__all__ = ["AcpClient", "AcpError"]
