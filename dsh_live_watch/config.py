"""config.py — 运行参数：集中定义、JSON 持久化。

为什么集中在这里：UI、采集、门控、冷备、MCP 都用同一份参数，
改一处就要到处同步。Settings 是唯一真源，UI 改完写回 config.json。
"""

from __future__ import annotations

import json
import time
from tempfile import NamedTemporaryFile
from dataclasses import dataclass, asdict, field
from pathlib import Path

# 分辨率名 → 采集尺寸（1080p 是底限之上的默认；native 按显示器物理分辨率）
RESOLUTIONS = {
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "1440p": (2560, 1440),
}


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


def parse_voice_wake_words(value: str) -> tuple[str, ...]:
    words = (word.strip() for word in value.replace("／", "/").split("/"))
    return tuple(dict.fromkeys(word for word in words if word))


@dataclass
class Settings:
    # —— 采集 ——
    start_minimized: bool = False
    shortcuts: dict[str, str] = field(default_factory=dict)
    privacy: bool = False
    source: str = "desktop"          # desktop | file | obs | srt
    resolution: str = "720p"         # 720p / 1080p / 1440p（1080p 与 720p 之间的可读性差异见 docs）
    fps: int = 10
    file_path: str = ""              # source == file 时用
    # —— 故事板 ——
    cells: int = 8
    sheet_width: int = 1800
    heartbeat_sec: float = 3.0       # 多久刷新一次故事板（不产生事件）
    # —— 门控 ——
    gate_min_abs: float = 5.0
    gate_k: float = 3.2
    # —— MCP ——
    port: int = 8791
    mcp_enabled: bool = True
    srt_port: int = 18930
    srt_secret: str = ""
    reaction_mode: str = 'auto'
    voice_vad: bool = True
    voice_verify: bool = False
    voice_profile: list[float] = field(default_factory=list)
    voice_similarity: float = .60
    voice_threshold: float = .25
    voice_test: bool = False
    voice_independent: bool = False
    voice_enabled: bool = False
    voice_asr_resident: bool = False
    voice_source: str = "device"
    voice_device: str = ""
    voice_application: str = ""
    voice_wake_word: str = "小助手"
    voice_wake_recordings: dict[str, list[dict]] = field(default_factory=dict)
    # —— 冷备 ——
    cold_backup: bool = True
    cold_backup_dir: str = ""        # 空 = <项目>/recordings
    cold_backup_fps: int = 6
    cold_backup_height: int = 1080
    archive_retention_minutes: int = 60   # 滚动保留分钟数（5–1440），超时即删
    # —— 本地小模型分流 ——
    vlm_enabled: bool = False
    vlm_url: str = "http://127.0.0.1:9931"
    vlm_model: str = "local"
    # —— 本地概览（沿用旧配置键）——
    wake_interval_sec: int = 0       # 0 = 模型启用时采用默认频率
    # —— 预设（游戏 ROI）——
    presets_dir: str = "presets"
    # —— 键鼠只读（可选）——
    activity_tracking: bool = False
    # —— 窗口几何（下次打开记住大小）——
    window_w: int = 1180
    window_h: int = 720

    @property
    def capture_size(self) -> tuple[int, int]:
        if self.resolution in RESOLUTIONS:
            return RESOLUTIONS[self.resolution]
        return RESOLUTIONS["720p"]

    @property
    def backup_dir(self) -> Path:
        return Path(self.cold_backup_dir) if self.cold_backup_dir else (_root() / "recordings")

    def to_dict(self) -> dict:
        return asdict(self)

    def normalize(self) -> "Settings":
        """把 JSON 里手改坏的值拉回合法区间。

        没有这层，config.json 里写 cells=0 会在 Storyboard 里 `// cols` 除零，
        pythonw 下表现成"启动失败"弹框，用户根本不知道是自己手滑。
        """
        def _num(name, lo, hi, cast=int):
            try:
                v = cast(getattr(self, name))
            except (TypeError, ValueError):
                v = None
            if v is None or not (lo <= v <= hi):
                v = getattr(Settings(), name)
            setattr(self, name, v)

        if self.resolution not in RESOLUTIONS:
            self.resolution = "720p"
        if self.source not in ("desktop", "obs", "file", "srt"):
            self.source = "desktop"
        _num("fps", 1, 30)
        _num("cells", 2, 20)
        _num("sheet_width", 600, 4000)
        _num("port", 1024, 65535)
        _num("cold_backup_fps", 1, 60)
        _num("cold_backup_height", 120, 2160)
        if type(self.archive_retention_minutes) is bool:
            self.archive_retention_minutes = 60
        _num("archive_retention_minutes", 5, 1440)
        _num("wake_interval_sec", 0, 86400)
        _num("window_w", 640, 8000)
        _num("window_h", 480, 8000)
        _num("heartbeat_sec", 0.5, 600.0, float)
        _num("gate_min_abs", 0.5, 200.0, float)
        _num("gate_k", 1.0, 20.0, float)
        if not isinstance(self.file_path, str):
            self.file_path = ""
        if not isinstance(self.cold_backup_dir, str):
            self.cold_backup_dir = ""
        if not isinstance(self.vlm_url, str):
            self.vlm_url = Settings().vlm_url
        if not isinstance(self.vlm_model, str):
            self.vlm_model = Settings().vlm_model
        if not isinstance(self.voice_device, str):
            self.voice_device = ""
        if self.voice_source not in ("device", "application", "system", "tts_mic", "tts_playback"):
            self.voice_source = "device"
        if not isinstance(self.voice_application, str):
            self.voice_application = ""
        self.voice_application = self.voice_application.strip()
        words = parse_voice_wake_words(self.voice_wake_word) if isinstance(self.voice_wake_word, str) else ()
        self.voice_wake_word = "/".join(words) or Settings().voice_wake_word
        self.voice_wake_recordings = {
            word: samples for word, samples in self.voice_wake_recordings.items()
            if word in words and isinstance(samples, list) and all(isinstance(sample, dict) for sample in samples)
        } if isinstance(self.voice_wake_recordings, dict) else {}
        _num("srt_port", 1024, 65535)
        if not isinstance(self.srt_secret, str):
            self.srt_secret = ""
        _num("voice_threshold", .1, .7, float)
        _num("voice_similarity", .2, .9, float)
        if self.reaction_mode not in ('auto', 'local', 'quiet'):
            self.reaction_mode = 'auto'
        for option in ('voice_vad', 'voice_test', 'voice_verify', 'voice_independent'):
            setattr(self, option, getattr(self, option) is True)
        if (not isinstance(self.voice_profile, list) or len(self.voice_profile) != 192
                or any(type(n) not in (int, float) or not -1 <= n <= 1 for n in self.voice_profile)):
            self.voice_profile = []
        self.voice_enabled = self.voice_enabled is True
        self.voice_asr_resident = self.voice_asr_resident is True
        self.start_minimized = self.start_minimized is True
        self.privacy = self.privacy is True
        if not isinstance(self.shortcuts, dict):
            self.shortcuts = {}
        self.shortcuts = {key: value for key, value in self.shortcuts.items() if isinstance(value, str)}
        return self

    @classmethod
    def from_dict(cls, d: dict) -> "Settings":
        # 旧键 archive_retention_days（单位天，0 = 永不清理）迁移为分钟：
        # 正数按 天×1440 换算并封顶到 1440（24 小时上限），0（永不清理）落到新默认 60。
        if "archive_retention_minutes" not in d and "archive_retention_days" in d:
            try:
                days = int(d["archive_retention_days"])
            except (TypeError, ValueError):
                days = 0
            minutes = min(days * 1440, 1440) if days > 0 else 60
            d = dict(d, archive_retention_minutes=minutes)
        known = {f: d.get(f) for f in cls.__dataclass_fields__ if f in d}
        return cls(**known).normalize()


def config_path() -> Path:
    return _root() / "config.json"


def load_settings(notify=None) -> Settings:
    p = config_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("需要 JSON 对象")
        return Settings.from_dict(data)
    except FileNotFoundError:
        return Settings()
    except (ValueError, TypeError, OverflowError):
        backup = p.with_suffix(f".broken-{time.time_ns()}.json")
        p.rename(backup)
        if notify:
            notify(f"配置损坏，已备份为 {backup.name}。本次使用默认设置。")
        return Settings()


def save_settings(s: Settings) -> None:
    path = config_path()
    with NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        pending = Path(staged.name)
    try:
        pending.write_text(json.dumps(s.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
