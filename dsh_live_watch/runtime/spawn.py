"""spawn.py — 所有子进程的唯一出口。

**这是修"黑框 ffmpeg"的地方**：pythonw 是 GUI 子系统，spawn 控制台程序时
Windows 会新开一个控制台窗口。所有调用必须带 CREATE_NO_WINDOW。
散落的 `subprocess.Popen(...)` 是不可能记得每次都加的，所以集中到这里。
"""

from __future__ import annotations

import os
import subprocess

CREATE_NO_WINDOW = 0x08000000
_IS_WIN = os.name == "nt"


def _flags() -> int:
    return CREATE_NO_WINDOW if _IS_WIN else 0


def popen(args: list[str], *, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
          bufsize: int = 0, stdin=subprocess.DEVNULL) -> subprocess.Popen:
    """后台常驻进程（采集/冷备）。不带控制台窗口。"""
    return subprocess.Popen(
        args, stdin=stdin, stdout=stdout, stderr=stderr, bufsize=bufsize,
        creationflags=_flags(), close_fds=True,
    )


def run(args: list[str], *, timeout: float = 10.0,
        input_data: bytes | None = None) -> subprocess.CompletedProcess:
    """一次性命令（探活）。不带控制台窗口。"""
    return subprocess.run(
        args, capture_output=True, timeout=timeout, input=input_data,
        creationflags=_flags(), close_fds=True,
    )
