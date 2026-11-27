"""跨平台配置管理（支持 Windows 与 macOS）"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional


APP_NAME = "AntigravityQuotaHUD"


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


@dataclass
class HudConfig:
    # dock: 自动吸附到 Antigravity 窗口顶部标题栏空白处
    # float: 自由拖动悬浮置顶
    dock_mode: str = "dock"
    # 仅在 Antigravity 处于前台/活跃时显示（融入软件，不遮挡其他应用）
    only_with_antigravity: bool = True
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
    # 窗口透明度 (0.6 - 1.0)
    opacity: float = 0.96
    # 主条优先展示的分组关键词
    primary_group_keyword: str = "gemini"

    @classmethod
    def load(cls) -> "HudConfig":
        path = get_config_path()
        if not path.exists():
            cfg = cls()
            cfg.save()
            return cfg
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
            filtered = {k: v for k, v in raw.items() if k in valid_keys}
            cfg = cls(**filtered)
            if cfg.refresh_seconds not in (30, 60, 120, 300):
                cfg.refresh_seconds = 60
            if cfg.dock_mode not in ("dock", "float"):
                cfg.dock_mode = "dock"
            if cfg.theme not in ("auto", "dark", "light"):
                cfg.theme = "auto"
            return cfg
        except Exception:
            return cls()

    def save(self) -> None:
        path = get_config_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(path)
