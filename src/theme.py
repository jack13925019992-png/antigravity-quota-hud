"""跨平台主题检测与融合配色方案（自动匹配 Antigravity 深浅色视觉）"""
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class ThemePalette:
    name: str
    is_dark: bool
    # 融合顶栏胶囊
    pill_bg: str
    pill_border: str
    pill_hover_bg: str
    # 详情面板
    panel_bg: str
    panel_border: str
    card_bg: str
    card_border: str
    # 文本色
    text_primary: str
    text_secondary: str
    text_muted: str
    divider: str
    # 血条轨道（已消耗区域）
    track_bg: str
    track_tick: str
    # 按钮
    btn_bg: str
    btn_hover: str
    btn_active_bg: str
    btn_active_text: str
    # 消耗提示色
    delta_down: str
    delta_up: str


DARK_PALETTE = ThemePalette(
    name="dark",
    is_dark=True,
    pill_bg="rgba(26, 28, 34, 232)",
    pill_border="rgba(255, 255, 255, 26)",
    pill_hover_bg="rgba(34, 37, 46, 244)",
    panel_bg="rgba(22, 24, 30, 246)",
    panel_border="rgba(255, 255, 255, 30)",
    card_bg="rgba(33, 36, 45, 220)",
    card_border="rgba(255, 255, 255, 18)",
    text_primary="#F3F4F6",
    text_secondary="#B8BFC9",
    text_muted="#7D8594",
    divider="rgba(255, 255, 255, 24)",
    track_bg="rgba(255, 255, 255, 24)",
    track_tick="rgba(255, 255, 255, 42)",
    btn_bg="rgba(255, 255, 255, 14)",
    btn_hover="rgba(255, 255, 255, 28)",
    btn_active_bg="rgba(59, 130, 246, 56)",
    btn_active_text="#93C5FD",
    delta_down="#FB923C",
    delta_up="#34D399",
)

LIGHT_PALETTE = ThemePalette(
    name="light",
    is_dark=False,
    pill_bg="rgba(248, 250, 252, 238)",
    pill_border="rgba(15, 23, 42, 24)",
    pill_hover_bg="rgba(255, 255, 255, 248)",
    panel_bg="rgba(252, 253, 255, 248)",
    panel_border="rgba(15, 23, 42, 26)",
    card_bg="rgba(241, 245, 249, 230)",
    card_border="rgba(15, 23, 42, 16)",
    text_primary="#0F172A",
    text_secondary="#475569",
    text_muted="#64748B",
    divider="rgba(15, 23, 42, 22)",
    track_bg="rgba(15, 23, 42, 22)",
    track_tick="rgba(15, 23, 42, 36)",
    btn_bg="rgba(15, 23, 42, 10)",
    btn_hover="rgba(15, 23, 42, 22)",
    btn_active_bg="rgba(37, 99, 235, 32)",
    btn_active_text="#1D4ED8",
    delta_down="#EA580C",
    delta_up="#059669",
)


def detect_system_dark() -> bool:
    """跨平台检测操作系统当前深色模式"""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return int(val) == 0
        except OSError:
            return True
    elif sys.platform == "darwin":
        try:
            res = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            return "dark" in res.stdout.lower()
        except Exception:
            return True
    return True


def resolve_palette(theme_setting: str) -> ThemePalette:
    if theme_setting == "dark":
        return DARK_PALETTE
    if theme_setting == "light":
        return LIGHT_PALETTE
    return DARK_PALETTE if detect_system_dark() else LIGHT_PALETTE


def gauge_colors(remaining_pct: float) -> tuple[str, str, str]:
    """根据剩余百分比返回 (起点色, 终点色, 文字强调色) — 剩余越多越绿，消耗越多越红"""
    if remaining_pct >= 50.0:
        return ("#10B981", "#34D399", "#10B981")
    if remaining_pct >= 20.0:
        return ("#F59E0B", "#FBBF24", "#D97706")
    return ("#EF4444", "#F87171", "#EF4444")
