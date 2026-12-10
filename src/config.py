"""跨平台配置管理（支持 Windows 与 macOS）"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional


APP_NAME = "AntigravityQuotaHUD"

FOLLOW_ALL_AI = "all_ai"
FOLLOW_ANTIGRAVITY_ONLY = "antigravity_only"
FOLLOW_ALWAYS = "always"
VALID_FOLLOW_MODES = (FOLLOW_ALL_AI, FOLLOW_ANTIGRAVITY_ONLY, FOLLOW_ALWAYS)

DEFAULT_PRIMARY_GROUPS: dict[str, str] = {
    "antigravity": "gemini",
    "claude": "claude",
    "chatgpt": "chatgpt",
}

DEFAULT_BRAVE_KEYWORDS: dict[str, list[str]] = {
    "claude": ["claude"],
    "chatgpt": ["chatgpt"],
}


def get_app_data_dir() -> Path:
    """获取跨平台应用数据目录"""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        path = base / APP_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        path = base / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_config_path() -> Path:
    return get_app_data_dir() / "config.json"


def get_log_path() -> Path:
    return get_app_data_dir() / "hud.log"


def get_provider_secrets_path() -> Path:
    """获取各平台只读凭据本机存储路径"""
    return get_app_data_dir() / "provider_secrets.json"


def get_chatgpt_state_path() -> Path:
    """获取 ChatGPT 本地滑动窗口统计状态文件路径"""
    return get_app_data_dir() / "chatgpt_state.json"


def _normalize_primary_groups(raw: object, legacy_kw: str) -> dict[str, str]:
    result = dict(DEFAULT_PRIMARY_GROUPS)
    if isinstance(raw, dict):
        for k, v in raw.items():
            key = str(k).strip().lower()
            val = str(v).strip().lower()
            if key and val:
                result[key] = val
    if legacy_kw and (not isinstance(raw, dict) or "antigravity" not in raw):
        result["antigravity"] = legacy_kw.strip().lower()
    return result


def _normalize_brave_keywords(raw: object) -> dict[str, list[str]]:
    result = {k: list(v) for k, v in DEFAULT_BRAVE_KEYWORDS.items()}
    if isinstance(raw, dict):
        for k in ("claude", "chatgpt"):
            vals = raw.get(k)
            if isinstance(vals, list):
                cleaned = [str(item).strip() for item in vals if str(item).strip()]
                if cleaned:
                    result[k] = cleaned
    return result


@dataclass
class HudConfig:
    # dock: 自动吸附到目标窗口顶部标题栏空白处
    # float: 自由拖动悬浮置顶
    dock_mode: str = "dock"
    # 兼容旧版字段（随 follow_mode 自动同步：always -> False，其余 -> True）
    only_with_antigravity: bool = True
    # 三态跟随模式: antigravity_only (仅随反重力) / all_ai (跟随全部 AI) / always (常驻显示)
    follow_mode: str = FOLLOW_ANTIGRAVITY_ONLY
    # 主题: auto / dark / light
    theme: str = "auto"
    # 自动刷新间隔（秒）: 30 / 60 / 120
    refresh_seconds: int = 60
    # 展开面板是否固定显示
    detail_pinned: bool = False
    # 低额度桌面提醒
    alert_enabled: bool = True
    # 开机自启
    autostart: bool = False
    # 自由模式记忆坐标 [x, y]
    free_pos: Optional[list[int]] = None
    # 吸附水平微调偏移（像素，正数向右，负数向左）
    dock_offset_x: int = 0
    # 吸附垂直微调偏移（像素，正数向下，负数向上）
    dock_offset_y: int = 0
    # macOS 标题栏左侧避让基准宽度（避开红黄绿按钮与对话标题文字）
    mac_left_safe_px: int = 390
    # macOS 标题栏右侧避让基准宽度（避开右上角功能按钮）
    mac_right_safe_px: int = 155
    # macOS 是否在顶部系统菜单栏显示兜底图标（默认隐藏，纯小胶囊无感贴合）
    show_menu_bar_icon: bool = False
    # 窗口透明度 (0.6 - 1.0)
    opacity: float = 0.96
    # 主条优先展示的分组关键词（Antigravity 兼容字段）
    primary_group_keyword: str = "gemini"
    # 按平台分别记忆顶栏主显分组关键词
    primary_groups: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_PRIMARY_GROUPS))
    # Brave 窗口标题匹配关键词
    brave_title_keywords: dict[str, list[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in DEFAULT_BRAVE_KEYWORDS.items()}
    )

    def get_primary_group(self, platform_id: str) -> str:
        pid = (platform_id or "antigravity").strip().lower()
        if pid in self.primary_groups and self.primary_groups[pid]:
            return self.primary_groups[pid]
        if pid == "antigravity":
            return self.primary_group_keyword or "gemini"
        return DEFAULT_PRIMARY_GROUPS.get(pid, pid)

    def set_primary_group(self, platform_id: str, keyword: str) -> None:
        pid = (platform_id or "antigravity").strip().lower()
        kw = (keyword or "").strip().lower() or DEFAULT_PRIMARY_GROUPS.get(pid, pid)
        self.primary_groups[pid] = kw
        if pid == "antigravity":
            self.primary_group_keyword = kw

    def cycle_follow_mode(self) -> str:
        cur = self.follow_mode if self.follow_mode in VALID_FOLLOW_MODES else FOLLOW_ALL_AI
        nxt = VALID_FOLLOW_MODES[(VALID_FOLLOW_MODES.index(cur) + 1) % len(VALID_FOLLOW_MODES)]
        self.follow_mode = nxt
        self.only_with_antigravity = (nxt != FOLLOW_ALWAYS)
        return nxt

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "HudConfig":
        cfg_path = path or get_config_path()
        if not cfg_path.exists():
            cfg = cls()
            cfg.save(cfg_path)
            return cfg
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return cls()
            valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
            filtered = {k: v for k, v in raw.items() if k in valid_keys}
            cfg = cls(**filtered)

            # 平滑迁移旧配置（无 follow_mode 字段时）
            if "follow_mode" not in raw:
                if raw.get("only_with_antigravity") is False:
                    cfg.follow_mode = FOLLOW_ALWAYS
                else:
                    cfg.follow_mode = FOLLOW_ANTIGRAVITY_ONLY
            elif cfg.follow_mode not in VALID_FOLLOW_MODES:
                cfg.follow_mode = FOLLOW_ANTIGRAVITY_ONLY

            cfg.only_with_antigravity = (cfg.follow_mode != FOLLOW_ALWAYS)
            if cfg.refresh_seconds not in (30, 60, 120, 300):
                cfg.refresh_seconds = 60
            if cfg.dock_mode not in ("dock", "float"):
                cfg.dock_mode = "dock"
            if cfg.theme not in ("auto", "dark", "light"):
                cfg.theme = "auto"
            cfg.dock_offset_x = max(-400, min(400, int(cfg.dock_offset_x or 0)))
            cfg.dock_offset_y = max(-40, min(40, int(cfg.dock_offset_y or 0)))
            cfg.mac_left_safe_px = max(110, min(600, int(cfg.mac_left_safe_px or 390)))
            cfg.mac_right_safe_px = max(80, min(400, int(cfg.mac_right_safe_px or 155)))
            cfg.show_menu_bar_icon = bool(cfg.show_menu_bar_icon)

            cfg.primary_groups = _normalize_primary_groups(
                raw.get("primary_groups"),
                str(raw.get("primary_group_keyword") or cfg.primary_group_keyword or "gemini"),
            )
            cfg.primary_group_keyword = cfg.primary_groups.get("antigravity", "gemini")
            cfg.brave_title_keywords = _normalize_brave_keywords(raw.get("brave_title_keywords"))
            return cfg
        except Exception:
            return cls()

    def save(self, path: Optional[Path] = None) -> None:
        cfg_path = path or get_config_path()
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        self.only_with_antigravity = (self.follow_mode != FOLLOW_ALWAYS)
        tmp = cfg_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(cfg_path)
