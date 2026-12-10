"""paths.py — 项目根目录与关键路径的唯一来源。

为什么不各模块自己拼 `__file__.parents[...]`：包结构一改就全崩。
这里算一次，其它模块只 import 常量。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FFMPEG = ROOT / "vendor" / "ffmpeg" / "ffmpeg.exe"
PROCESS_AUDIO = ROOT / "vendor" / "process-audio.exe"
LLAMA_SERVER = ROOT / "vendor" / "llama.cpp" / "llama-server.exe"
MODELS_DIR = ROOT / "models"
PRESETS_DIR = ROOT / "presets"
RECORDINGS_DIR = ROOT / "recordings"
CONFIG_FILE = ROOT / "config.json"
PYDEPS = ROOT / "pydeps"


def ffmpeg_path() -> str:
    """优先用随项目带的 ffmpeg；没有就退回 PATH（可能是 2018 年的老版本，无 ddagrab）。"""
    return str(FFMPEG) if FFMPEG.exists() else "ffmpeg"
