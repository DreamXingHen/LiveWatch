# -*- coding: utf-8 -*-
"""双击运行：pythonw 是 GUI 子系统，不会有控制台窗口。关窗即退出。

import 阶段就可能失败（缺依赖/路径错），所以这里也要兜住：
失败时写 logs/crash.log 并弹消息框，而不是双击没反应。
"""

import os
import sys
import traceback

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
sys.path.insert(0, os.path.join(here, "pydeps"))


def _fatal(exc_type, exc, tb):
    try:
        logdir = os.path.join(here, "logs")
        os.makedirs(logdir, exist_ok=True)
        path = os.path.join(logdir, "crash.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n===== 启动失败 =====\n")
            traceback.print_exception(exc_type, exc, tb, file=f)
    except Exception:
        path = "(日志写入失败)"
    try:
        import ctypes
        hint = ""
        if "database" in str(exc).lower() or isinstance(exc, PermissionError):
            hint = "\n请用 Start-LiveWatch.cmd --check 检查数据目录写入权限。若脚本正常，请检查 EXE 启动权限。"
        ctypes.windll.user32.MessageBoxW(
            None,
            "启动失败：\n%s: %s\n\n完整堆栈：\n%s" % (exc_type.__name__, exc, path) + hint,
            "dsh-live-watch", 0x10,
        )
    except Exception:
        pass


try:
    from dsh_live_watch.app import main
except BaseException:
    _fatal(*sys.exc_info())
    raise SystemExit(1)

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:
        _fatal(*sys.exc_info())
        raise SystemExit(1)
