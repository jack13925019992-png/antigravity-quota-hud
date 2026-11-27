"""跨平台主题检测与宿主表面同源配色方案（自动跟随 Antigravity 深浅色表面）"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class ThemePalette:
    name: str
    is_dark: bool
    host_surface_hex: str
    # 融合顶栏胶囊（纯十六进制背景供对比度验证 + 渲染色）
    pill_bg_hex: str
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
    host_surface_hex="#070708",
    pill_bg_hex="#0D0E12",
    pill_bg="rgba(13, 14, 18, 248)",
    pill_border="rgba(255, 255, 255, 34)",
    pill_hover_bg="rgba(22, 24, 30, 252)",
    panel_bg="rgba(14, 15, 20, 248)",
    panel_border="rgba(255, 255, 255, 32)",
    card_bg="rgba(24, 26, 34, 232)",
    card_border="rgba(255, 255, 255, 20)",
    text_primary="#F3F4F6",
    text_secondary="#B8BFC9",
    text_muted="#8A93A2",
    divider="rgba(255, 255, 255, 24)",
    track_bg="rgba(255, 255, 255, 28)",
    track_tick="rgba(255, 255, 255, 48)",
    btn_bg="rgba(255, 255, 255, 16)",
    btn_hover="rgba(255, 255, 255, 30)",
    btn_active_bg="rgba(59, 130, 246, 56)",
    btn_active_text="#93C5FD",
    delta_down="#FB923C",
    delta_up="#34D399",
)

LIGHT_PALETTE = ThemePalette(
    name="light",
    is_dark=False,
    host_surface_hex="#F8FAFC",
    pill_bg_hex="#F8FAFC",
    pill_bg="rgba(248, 250, 252, 248)",
    pill_border="rgba(15, 23, 42, 28)",
    pill_hover_bg="rgba(255, 255, 255, 252)",
    panel_bg="rgba(252, 253, 255, 248)",
    panel_border="rgba(15, 23, 42, 26)",
    card_bg="rgba(241, 245, 249, 236)",
    card_border="rgba(15, 23, 42, 18)",
    text_primary="#0F172A",
    text_secondary="#475569",
    text_muted="#64748B",
    divider="rgba(15, 23, 42, 22)",
    track_bg="rgba(15, 23, 42, 24)",
    track_tick="rgba(15, 23, 42, 42)",
    btn_bg="rgba(15, 23, 42, 10)",
    btn_hover="rgba(15, 23, 42, 22)",
    btn_active_bg="rgba(37, 99, 235, 32)",
    btn_active_text="#1D4ED8",
    delta_down="#EA580C",
    delta_up="#059669",
)

_HOST_CACHE_MTIME: float = -1.0
_HOST_CACHE_HEX: Optional[str] = None


def _host_app_storage_path() -> Optional[Path]:
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "Antigravity" / "app_storage.json"
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Antigravity" / "app_storage.json"
    return None


def read_host_surface_color() -> Optional[str]:
    """从宿主 Antigravity app_storage.json 原始数据读取真实表面色（如 #070708）"""
    global _HOST_CACHE_MTIME, _HOST_CACHE_HEX
    path = _host_app_storage_path()
    if not path or not path.is_file():
        return None
    try:
        mtime = path.stat().st_mtime
        if mtime == _HOST_CACHE_MTIME:
            return _HOST_CACHE_HEX
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        raw_hex = str(data.get("hubSurfaceBackgroundColor") or "").strip()
        if len(raw_hex) == 7 and raw_hex.startswith("#"):
            _HOST_CACHE_MTIME = mtime
            _HOST_CACHE_HEX = raw_hex.upper()
            return _HOST_CACHE_HEX
        _HOST_CACHE_MTIME = mtime
        _HOST_CACHE_HEX = None
        return None
    except Exception:
        return _HOST_CACHE_HEX


def _parse_hex_rgb(hex_color: str) -> tuple[int, int, int]:
    s = hex_color.strip().lstrip("#")
    if len(s) != 6:
        raise ValueError(f"Invalid hex color: {hex_color}")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def relative_luminance(hex_color: str) -> float:
    """按 WCAG 2.1 标准计算相对亮度 Y ∈ [0.0, 1.0]"""
    r, g, b = _parse_hex_rgb(hex_color)
    channels = []
    for c in (r / 255.0, g / 255.0, b / 255.0):
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(hex1: str, hex2: str) -> float:
    """计算两个十六进制颜色的 WCAG 2.1 对比度"""
    l1 = relative_luminance(hex1)
    l2 = relative_luminance(hex2)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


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


def _build_dark_from_host(host_hex: str) -> ThemePalette:
    r, g, b = _parse_hex_rgb(host_hex)
    # 与宿主底色同源略抬升 6~10 亮度阶，形成微雕层差而绝不突兀
    pr, pg, pb = min(255, r + 6), min(255, g + 7), min(255, b + 10)
    pill_hex = f"#{pr:02X}{pg:02X}{pb:02X}"
    return ThemePalette(
        name="dark",
        is_dark=True,
        host_surface_hex=host_hex,
        pill_bg_hex=pill_hex,
        pill_bg=f"rgba({pr}, {pg}, {pb}, 248)",
        pill_border="rgba(255, 255, 255, 34)",
        pill_hover_bg=f"rgba({min(255, pr + 8)}, {min(255, pg + 8)}, {min(255, pb + 10)}, 252)",
        panel_bg=f"rgba({pr}, {pg}, {pb}, 248)",
        panel_border="rgba(255, 255, 255, 32)",
        card_bg="rgba(24, 26, 34, 232)",
        card_border="rgba(255, 255, 255, 20)",
        text_primary="#F3F4F6",
        text_secondary="#B8BFC9",
        text_muted="#8A93A2",
        divider="rgba(255, 255, 255, 24)",
        track_bg="rgba(255, 255, 255, 28)",
        track_tick="rgba(255, 255, 255, 48)",
        btn_bg="rgba(255, 255, 255, 16)",
        btn_hover="rgba(255, 255, 255, 30)",
        btn_active_bg="rgba(59, 130, 246, 56)",
        btn_active_text="#93C5FD",
        delta_down="#FB923C",
        delta_up="#34D399",
    )


def _build_light_from_host(host_hex: str) -> ThemePalette:
    r, g, b = _parse_hex_rgb(host_hex)
    pr, pg, pb = max(235, min(255, r)), max(238, min(255, g)), max(242, min(255, b))
    pill_hex = f"#{pr:02X}{pg:02X}{pb:02X}"
    return ThemePalette(
        name="light",
        is_dark=False,
        host_surface_hex=host_hex,
        pill_bg_hex=pill_hex,
        pill_bg=f"rgba({pr}, {pg}, {pb}, 248)",
        pill_border="rgba(15, 23, 42, 28)",
        pill_hover_bg="rgba(255, 255, 255, 252)",
        panel_bg="rgba(252, 253, 255, 248)",
        panel_border="rgba(15, 23, 42, 26)",
        card_bg="rgba(241, 245, 249, 236)",
        card_border="rgba(15, 23, 42, 18)",
        text_primary="#0F172A",
        text_secondary="#475569",
        text_muted="#64748B",
        divider="rgba(15, 23, 42, 22)",
        track_bg="rgba(15, 23, 42, 24)",
        track_tick="rgba(15, 23, 42, 42)",
        btn_bg="rgba(15, 23, 42, 10)",
        btn_hover="rgba(15, 23, 42, 22)",
        btn_active_bg="rgba(37, 99, 235, 32)",
        btn_active_text="#1D4ED8",
        delta_down="#EA580C",
        delta_up="#059669",
    )


def resolve_palette(theme_setting: str, sampled_hex: Optional[str] = None) -> ThemePalette:
    if theme_setting == "dark":
        return DARK_PALETTE
    if theme_setting == "light":
        return LIGHT_PALETTE

    # auto 模式：优先使用宿主实时采样色或 app_storage.json 原始表面色，最后才回退 OS 主题
    host_hex = sampled_hex or read_host_surface_color()
    if host_hex:
        try:
            lum = relative_luminance(host_hex)
            if lum < 0.35:
                return _build_dark_from_host(host_hex)
            return _build_light_from_host(host_hex)
        except ValueError:
            pass

    return DARK_PALETTE if detect_system_dark() else LIGHT_PALETTE


def gauge_colors(remaining_pct: float) -> tuple[str, str, str]:
    """根据剩余百分比返回 (起点色, 终点色, 文字强调色) — 剩余越多越绿，消耗越多越红"""
    if remaining_pct >= 50.0:
        return ("#10B981", "#34D399", "#10B981")
    if remaining_pct >= 20.0:
        return ("#F59E0B", "#FBBF24", "#D97706")
    return ("#EF4444", "#F87171", "#EF4444")
