"""presets.py — 游戏预设：ROI 关注区域 + 转接规则。

一个预设 = 一个 JSON：
{
  "game": "overwatch",
  "process": "Overwatch.exe",
  "roi": [{"name":"killfeed","rect":[0.62,0.06,0.36,0.16]}],
  "events": [{"name":"kill","signal":"roi","roi":"killfeed","hint":"击杀播报里出现你的名字"}]
}

坐标归一化（0–1 相对源画面），换分辨率不用重做。
软件不猜击杀内容：ROI 只是把"那一小块的原生分辨率图"切出来放进转接包，
由 agent（大模型）去看。小模型只负责"这一块变了没有"。
"""

from __future__ import annotations

import json
from pathlib import Path

from ..core.presets import valid_rect
from ..paths import PRESETS_DIR, ROOT


def load_presets(presets_dir: str = "presets") -> list[dict]:
    d = Path(presets_dir)
    if not d.is_absolute():
        d = ROOT / presets_dir
    if not d.exists():
        d = PRESETS_DIR
    if not d.exists():
        return []
    out = []
    for f in sorted(d.glob("*.json")):
        try:
            p = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(p, dict) and isinstance(p.get("process"), str) and p["process"].strip():
                regions = p.get("roi")
                p["roi"] = [r for r in regions if isinstance(r, dict) and valid_rect(r.get("rect"))] if isinstance(regions, list) else []
                p["_file"] = f.name
                out.append(p)
        except Exception:
            continue
    return out
