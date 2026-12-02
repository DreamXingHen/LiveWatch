# -*- coding: utf-8 -*-
"""命令行自测：`python -m dsh_live_watch.wake --prompt "..."

用途：在接进采集循环之前，先手动验证 ACP 通道能不能起来、能不能拿到回复。
刻意不依赖 PySide6，可以在没有 GUI 的环境里跑。
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from .acp import AcpClient, AcpError

# Windows 桌面版把 CLI 放在安装目录下的 runtime 里，不在 PATH 上。
_DESKTOP_DSH = Path(r"D:\DSH\resources\runtime\cli\bin\dsh.cmd")


def default_agent_argv():
    """默认用 DSH 的 ACP profile；找不到就报错，让调用方显式指定。"""
    override = os.environ.get("LW_ACP_AGENT", "").strip()
    if override:
        return override.split()
    found = shutil.which("dsh")
    if found:
        return [found, "acp"]
    if _DESKTOP_DSH.is_file():
        return [str(_DESKTOP_DSH), "acp"]
    raise SystemExit("找不到 dsh；请设置 LW_ACP_AGENT 指向你的 ACP agent 启动命令")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m dsh_live_watch.wake")
    parser.add_argument("--prompt", required=True, help="要发给 agent 的文本")
    parser.add_argument("--cwd", default=os.getcwd(), help="session 的工作目录（绝对路径）")
    parser.add_argument("--mcp", default="http://127.0.0.1:8791/mcp",
                        help="挂进 session 的 MCP 地址；传空字符串则不挂")
    parser.add_argument("--agent", default="", help="自定义 agent 启动命令，如 'gemini --acp'")
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    command = args.agent.split() if args.agent.strip() else default_agent_argv()
    log = (lambda msg: print(f"[wake] {msg}", file=sys.stderr, flush=True)) if args.verbose else None

    servers = []
    if args.mcp.strip():
        # ACP 的 headers 是 {name,value} 条目的数组（不是对象）；显式给空数组最稳。
        servers.append({"type": "http", "name": "livewatch",
                        "url": args.mcp.strip(), "headers": []})

    client = AcpClient(command, log=log)
    try:
        info = client.start()
        print(f"[wake] agent: {info.get('agentInfo')}", file=sys.stderr, flush=True)
        caps = (info.get("agentCapabilities") or {}).get("promptCapabilities") or {}
        if not caps.get("image", False):
            print("[wake] 注意：该 agent 不接受图片输入，只能传文本/路径", file=sys.stderr, flush=True)

        session = client.new_session(args.cwd, mcp_servers=servers)
        session_id = session.get("sessionId")
        print(f"[wake] session: {session_id}", file=sys.stderr, flush=True)

        print("---- 回复开始 ----", flush=True)
        result = client.prompt(session_id, args.prompt,
                               on_chunk=lambda piece: print(piece, end="", flush=True),
                               timeout=args.timeout)
        print("", flush=True)
        print("---- 回复结束 ----", flush=True)
        print(f"[wake] stopReason: {result.get('stopReason')}", file=sys.stderr, flush=True)
        return 0
    except AcpError as error:
        print(f"[wake] 失败：{error}", file=sys.stderr, flush=True)
        for line in client.stderr_tail[-10:]:
            print(f"[agent] {line}", file=sys.stderr, flush=True)
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
