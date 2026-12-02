"""crash.py — 崩溃兜底：pythonw 没有控制台，异常必须落到文件 + 弹窗，绝不能静默死掉。

为什么需要：双击 run.pyw 时 sys.stderr 是 None，未捕获异常会直接消失，
用户看到的是"双击没反应"。这里把 traceback 写进 logs/crash.log，并弹一个
系统消息框告诉你日志在哪。
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import traceback
from datetime import datetime

from ..paths import ROOT


def crash_log_path():
    return ROOT / "logs" / "crash.log"


def write_exc(exc_type, exc, tb, prefix: str = "") -> str:
    path = crash_log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} {prefix} =====\n")
            traceback.print_exception(exc_type, exc, tb, file=f)
    except Exception:
        pass
    return str(path)


def show_message(text: str, title: str = "dsh-live-watch") -> None:
    """不依赖 Qt 的兜底弹窗（Qt 还没起来时也能用）。"""
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)  # MB_ICONERROR
    except Exception:
        pass


def report(exc_type, exc, tb, prefix: str = "") -> None:
    path = write_exc(exc_type, exc, tb, prefix)
    try:
        sys.stderr.write(f"{prefix}\n{traceback.format_exception(exc_type, exc, tb)}")
    except Exception:
        pass
    show_message(
        f"程序遇到错误并停止。\n\n{exc_type.__name__}: {exc}\n\n"
        f"完整堆栈已写入：\n{path}\n\n"
        f"把这个文件发给我就能定位问题。"
    )


def install() -> None:
    """接管主线程与所有子线程的未捕获异常。"""
    def _hook(exc_type, exc, tb):
        report(exc_type, exc, tb, "uncaught(main)")

    def _thread_hook(args):
        report(args.exc_type, args.exc_value, args.exc_traceback,
               f"uncaught(thread:{getattr(args.thread, 'name', '?')})")

    sys.excepthook = _hook
    threading.excepthook = _thread_hook
    if os.name != "nt":
        return
