"""跨平台主题检测、Apple Titanium Monochrome 双光阶色彩体系与防闪白采样滤波"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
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
    pill_inner_highlight: str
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
    pill_border="rgba(255, 255, 255, 32)",
    pill_hover_bg="rgba(22, 24, 30, 252)",
    pill_inner_highlight="rgba(255, 255, 255, 30)",
    panel_bg="rgba(14, 15, 20, 246)",
    panel_border="rgba(255, 255, 255, 32)",
    card_bg="rgba(24, 26, 34, 232)",
    card_border="rgba(255, 255, 255, 20)",
    text_primary="#F3F4F6",
    text_secondary="#B8BFC9",
    text_muted="#8A93A2",
    divider="rgba(255, 255, 255, 22)",
    track_bg="rgba(255, 255, 255, 26)",
    track_tick="rgba(255, 255, 255, 42)",
    btn_bg="rgba(255, 255, 255, 14)",
    btn_hover="rgba(255, 255, 255, 28)",
    btn_active_bg="rgba(255, 255, 255, 38)",
    btn_active_text="#FFFFFF",
    delta_down="#E5B567",
    delta_up="#30D158",
)

LIGHT_PALETTE = ThemePalette(
    name="light",
    is_dark=False,
    host_surface_hex="#F8FAFC",
    pill_bg_hex="#F8FAFC",
    pill_bg="rgba(248, 250, 252, 248)",
    pill_border="rgba(15, 23, 42, 26)",
    pill_hover_bg="rgba(255, 255, 255, 252)",
    pill_inner_highlight="rgba(255, 255, 255, 220)",
    panel_bg="rgba(252, 253, 255, 248)",
    panel_border="rgba(15, 23, 42, 24)",
    card_bg="rgba(241, 245, 249, 236)",
    card_border="rgba(15, 23, 42, 16)",
    text_primary="#0F172A",
    text_secondary="#475569",
    text_muted="#64748B",
    divider="rgba(15, 23, 42, 20)",
    track_bg="rgba(15, 23, 42, 20)",
    track_tick="rgba(15, 23, 42, 36)",
    btn_bg="rgba(15, 23, 42, 9)",
    btn_hover="rgba(15, 23, 42, 20)",
    btn_active_bg="rgba(15, 23, 42, 22)",
    btn_active_text="#0F172A",
    delta_down="#B45309",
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


def hex_color_distance(hex1: str, hex2: str) -> float:
    """计算两个十六进制颜色的 RGB 欧氏距离，用于过滤轻微采样噪点"""
    try:
        r1, g1, b1 = _parse_hex_rgb(hex1)
        r2, g2, b2 = _parse_hex_rgb(hex2)
        return float(((r1 - r2) ** 2 + (g1 - g2) ** 2 + (b1 - b2) ** 2) ** 0.5)
    except ValueError:
        return 999.0


class ThemeSampleFilter:
    """实时采样防闪白滤波器：明暗极性翻转须连续多帧一致确认，过滤单帧弹窗掠过噪点"""

    def __init__(self, confirm_frames: int = 2) -> None:
        self._confirm_frames = max(1, int(confirm_frames))
        self._stable_hex: Optional[str] = None
        self._stable_is_dark: Optional[bool] = None
        self._pending_is_dark: Optional[bool] = None
        self._pending_hits: int = 0

    @property
    def stable_hex(self) -> Optional[str]:
        return self._stable_hex

    def feed(self, sampled_hex: Optional[str]) -> Optional[str]:
        if not sampled_hex:
            return self._stable_hex
        try:
            cand_dark = relative_luminance(sampled_hex) < 0.35
        except ValueError:
            return self._stable_hex

        if self._stable_is_dark is None:
            self._stable_hex = sampled_hex.upper()
            self._stable_is_dark = cand_dark
            self._pending_is_dark = None
            self._pending_hits = 0
            return self._stable_hex

        if cand_dark == self._stable_is_dark:
            self._stable_hex = sampled_hex.upper()
            self._pending_is_dark = None
            self._pending_hits = 0
            return self._stable_hex

        if self._pending_is_dark == cand_dark:
            self._pending_hits += 1
        else:
            self._pending_is_dark = cand_dark
            self._pending_hits = 1

        if self._pending_hits >= self._confirm_frames:
            self._stable_hex = sampled_hex.upper()
            self._stable_is_dark = cand_dark
            self._pending_is_dark = None
            self._pending_hits = 0
        return self._stable_hex


_SYS_DARK_CACHE_TS: float = 0.0
_SYS_DARK_CACHE_VAL: bool = True
_SYS_DARK_TTL_SECONDS: float = 5.0


def detect_system_dark(force_refresh: bool = False) -> bool:
    """跨平台检测操作系统当前深色模式（带 5 秒 TTL 缓存，避免高频轮询阻塞 UI 线程）"""
    global _SYS_DARK_CACHE_TS, _SYS_DARK_CACHE_VAL
    now_ts = time.monotonic()
    if not force_refresh and _SYS_DARK_CACHE_TS > 0.0 and (now_ts - _SYS_DARK_CACHE_TS) < _SYS_DARK_TTL_SECONDS:
        return _SYS_DARK_CACHE_VAL

    is_dark = True
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                is_dark = int(val) == 0
        except OSError:
            is_dark = True
    elif sys.platform == "darwin":
        read_ok = False
        try:
            from Foundation import NSUserDefaults  # type: ignore

            style = NSUserDefaults.standardUserDefaults().stringForKey_("AppleInterfaceStyle")
            is_dark = "dark" in str(style or "").lower()
            read_ok = True
        except Exception:
            read_ok = False
        if not read_ok:
            try:
                res = subprocess.run(
                    ["defaults", "read", "-g", "AppleInterfaceStyle"],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                )
                is_dark = "dark" in res.stdout.lower()
            except Exception:
                is_dark = True

    _SYS_DARK_CACHE_TS = now_ts
    _SYS_DARK_CACHE_VAL = is_dark
    return is_dark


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
        pill_border="rgba(255, 255, 255, 32)",
        pill_hover_bg=f"rgba({min(255, pr + 8)}, {min(255, pg + 8)}, {min(255, pb + 10)}, 252)",
        pill_inner_highlight="rgba(255, 255, 255, 30)",
        panel_bg=f"rgba({pr}, {pg}, {pb}, 246)",
        panel_border="rgba(255, 255, 255, 32)",
        card_bg="rgba(24, 26, 34, 232)",
        card_border="rgba(255, 255, 255, 20)",
        text_primary="#F3F4F6",
        text_secondary="#B8BFC9",
        text_muted="#8A93A2",
        divider="rgba(255, 255, 255, 22)",
        track_bg="rgba(255, 255, 255, 26)",
        track_tick="rgba(255, 255, 255, 42)",
        btn_bg="rgba(255, 255, 255, 14)",
        btn_hover="rgba(255, 255, 255, 28)",
        btn_active_bg="rgba(255, 255, 255, 38)",
        btn_active_text="#FFFFFF",
        delta_down="#E5B567",
        delta_up="#30D158",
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
        pill_border="rgba(15, 23, 42, 26)",
        pill_hover_bg="rgba(255, 255, 255, 252)",
        pill_inner_highlight="rgba(255, 255, 255, 220)",
        panel_bg="rgba(252, 253, 255, 248)",
        panel_border="rgba(15, 23, 42, 24)",
        card_bg="rgba(241, 245, 249, 236)",
        card_border="rgba(15, 23, 42, 16)",
        text_primary="#0F172A",
        text_secondary="#475569",
        text_muted="#64748B",
        divider="rgba(15, 23, 42, 20)",
        track_bg="rgba(15, 23, 42, 20)",
        track_tick="rgba(15, 23, 42, 36)",
        btn_bg="rgba(15, 23, 42, 9)",
        btn_hover="rgba(15, 23, 42, 20)",
        btn_active_bg="rgba(15, 23, 42, 22)",
        btn_active_text="#0F172A",
        delta_down="#B45309",
        delta_up="#059669",
    )


def resolve_palette(
    theme_setting: str,
    sampled_hex: Optional[str] = None,
    allow_host_file: bool = True,
) -> ThemePalette:
    if theme_setting == "dark":
        return DARK_PALETTE
    if theme_setting == "light":
        return LIGHT_PALETTE

    # auto 模式：优先使用滤波后的实时采样色；Antigravity 宿主允许回退读取 app_storage.json，最后回退 OS 主题
    host_hex = sampled_hex or (read_host_surface_color() if allow_host_file else None)
    if host_hex:
        try:
            lum = relative_luminance(host_hex)
            if lum < 0.35:
                return _build_dark_from_host(host_hex)
            return _build_light_from_host(host_hex)
        except ValueError:
            pass

    return DARK_PALETTE if detect_system_dark() else LIGHT_PALETTE


def gauge_colors(remaining_pct: float, is_dark: bool = True) -> tuple[str, str, str]:
    """5H 主轨单色光阶：(起点色, 终点色, 文字强调色)
    - >20%（日常态）：纯净液态霜白 / 浅色模式石墨碳黑，彻底融入黑曜石硬件质感
    - 10%~20%（Apple 低电量阈值）：低饱和香槟钛金
    - <=10%（告急）：Apple System Red
    """
    if remaining_pct > 20.0:
        if is_dark:
            return ("#D4D8E0", "#FFFFFF", "#F3F4F6")
        return ("#27272A", "#09090B", "#0F172A")
    if remaining_pct > 10.0:
        if is_dark:
            return ("#D49B35", "#F6CA70", "#F0BE5E")
        return ("#B45309", "#D97706", "#B45309")
    if is_dark:
        return ("#E5484D", "#FF6961", "#FF6961")
    return ("#DC2626", "#EF4444", "#DC2626")


def weekly_gauge_colors(remaining_pct: float, is_dark: bool = True) -> tuple[str, str, str]:
    """Weekly 副轨单色光阶：日常态使用同色系哑光钛银灰托底（与主轨霜白形成高级明度阶），<=20% 才触发提醒"""
    if remaining_pct <= 10.0:
        if is_dark:
            return ("#E5484D", "#FF6961", "#FF6961")
        return ("#DC2626", "#EF4444", "#DC2626")
    if remaining_pct <= 20.0:
        if is_dark:
            return ("#D49B35", "#F6CA70", "#F0BE5E")
        return ("#B45309", "#D97706", "#B45309")
    if is_dark:
        return ("#5C616B", "#8E95A2", "#B8BFC9")
    return ("#94A3B8", "#64748B", "#475569")


def status_dot_color(remaining_pct: float, is_dark: bool = True, stale_warn: bool = False) -> str:
    """左侧 5.5px 微型状态指示点（克制点睛：在线翡翠绿 / <=20% 香槟金 / <=10% 苹果红）"""
    if stale_warn:
        return "#D49B35" if is_dark else "#B45309"
    if remaining_pct > 20.0:
        return "#30D158" if is_dark else "#16A34A"
    if remaining_pct > 10.0:
        return "#F0BE5E" if is_dark else "#D97706"
    return "#FF453A" if is_dark else "#DC2626"


def build_menu_stylesheet(palette: ThemePalette) -> str:
    """生成 Apple macOS Sequoia 风格圆角弹出菜单样式（消除原生白底直角菜单）"""
    if palette.is_dark:
        bg = "#13151B"
        border = "rgba(255, 255, 255, 36)"
        hover_bg = "rgba(255, 255, 255, 26)"
        sep = "rgba(255, 255, 255, 20)"
    else:
        bg = "#FCFDFF"
        border = "rgba(15, 23, 42, 26)"
        hover_bg = "rgba(15, 23, 42, 16)"
        sep = "rgba(15, 23, 42, 18)"
    return (
        f"QMenu {{ background-color: {bg}; color: {palette.text_primary}; "
        f"border: 1px solid {border}; border-radius: 10px; padding: 5px; font-size: 12px; }}"
        f"QMenu::item {{ background-color: transparent; padding: 6px 14px; border-radius: 6px; margin: 1px 0px; }}"
        f"QMenu::item:selected {{ background-color: {hover_bg}; color: {palette.text_primary}; }}"
        f"QMenu::separator {{ height: 1px; background: {sep}; margin: 4px 8px; }}"
    )
