"""跨平台多目标窗口融合吸附探测、Brave 标题匹配、顶栏遮挡判定与实时事件追踪引擎（Windows Win32 + macOS Quartz/AppKit）"""
from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional


@dataclass
class TargetWindowInfo:
    """被吸附的目标 AI 宿主窗口信息"""
    left: int
    top: int
    right: int
    bottom: int
    title: str
    process_name: str
    is_foreground: bool
    is_minimized: bool
    hwnd: int = 0
    is_physical_px: bool = True
    sampled_bg_hex: Optional[str] = None
    free_span: Optional[tuple[int, int]] = None
    is_maximized: bool = False
    is_fullscreen: bool = False
    is_top_occluded: bool = False
    monitor_rect: Optional[tuple[int, int, int, int]] = None
    work_rect: Optional[tuple[int, int, int, int]] = None
    platform_id: str = "antigravity"  # "antigravity" | "claude" | "chatgpt"
    host_kind: str = "desktop"        # "desktop" | "brave"

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


TARGET_PROC_NAMES_WIN = {"antigravity.exe", "antigravity ide.exe"}
TARGET_APP_NAMES_MAC = {"antigravity", "antigravity ide"}

CLAUDE_PROC_NAMES_WIN = {"claude.exe"}
CLAUDE_APP_NAMES_MAC = {"claude"}
CLAUDE_BUNDLE_IDS_MAC = {"com.anthropic.claudefordesktop"}

CHATGPT_PROC_NAMES_WIN = {"chatgpt.exe"}
CHATGPT_APP_NAMES_MAC = {"chatgpt"}
CHATGPT_BUNDLE_IDS_MAC = {"com.openai.chat"}

BRAVE_PROC_NAMES_WIN = {"brave.exe"}
BRAVE_APP_NAMES_MAC = {"brave browser", "brave browser beta", "brave browser nightly"}
BRAVE_BUNDLE_PREFIXES_MAC = ("com.brave.browser",)

DEFAULT_BRAVE_TITLE_KEYWORDS: dict[str, list[str]] = {
    "claude": ["claude"],
    "chatgpt": ["chatgpt"],
}


def match_brave_title(
    title: str,
    brave_keywords: Optional[dict[str, list[str]]] = None,
) -> Optional[str]:
    """根据 Brave 窗口标题判断当前激活标签页所属 AI 平台（取最靠右匹配以降低标题互提误判）"""
    low = (title or "").strip().lower()
    if not low:
        return None
    kw_map = brave_keywords or DEFAULT_BRAVE_TITLE_KEYWORDS
    best_pos = -1
    best_platform: Optional[str] = None

    for pid in ("claude", "chatgpt"):
        keywords = kw_map.get(pid) or DEFAULT_BRAVE_TITLE_KEYWORDS.get(pid, [])
        for raw_kw in keywords:
            kw = str(raw_kw).strip().lower()
            if not kw:
                continue
            if all(ord(ch) < 128 for ch in kw):
                pattern = rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])"
                pos = -1
                for m in re.finditer(pattern, low):
                    pos = m.start()
            else:
                pos = low.rfind(kw)
            if pos > best_pos:
                best_pos = pos
                best_platform = pid

    return best_platform


def classify_target_window(
    process_name: str,
    title: str = "",
    follow_mode: str = "all_ai",
    platform_name: Optional[str] = None,
    bundle_id: str = "",
    brave_keywords: Optional[dict[str, list[str]]] = None,
) -> Optional[tuple[str, str]]:
    """跨平台统一窗口分类器，返回 (platform_id, host_kind) 或 None"""
    plat = platform_name or sys.platform
    proc = (process_name or "").strip().lower()
    bid = (bundle_id or "").strip().lower()

    if plat == "win32":
        if proc in TARGET_PROC_NAMES_WIN:
            return ("antigravity", "desktop")
        if follow_mode == "antigravity_only":
            return None
        if proc in CLAUDE_PROC_NAMES_WIN:
            return ("claude", "desktop")
        if proc in CHATGPT_PROC_NAMES_WIN:
            return ("chatgpt", "desktop")
        if proc in BRAVE_PROC_NAMES_WIN:
            matched = match_brave_title(title, brave_keywords)
            if matched:
                return (matched, "brave")
        return None

    # macOS 及类 Unix 识别规则
    if proc in TARGET_APP_NAMES_MAC:
        return ("antigravity", "desktop")
    if follow_mode == "antigravity_only":
        return None
    if proc in CLAUDE_APP_NAMES_MAC or bid in CLAUDE_BUNDLE_IDS_MAC:
        return ("claude", "desktop")
    if proc in CHATGPT_APP_NAMES_MAC or bid in CHATGPT_BUNDLE_IDS_MAC:
        return ("chatgpt", "desktop")
    if proc in BRAVE_APP_NAMES_MAC or any(bid.startswith(p) for p in BRAVE_BUNDLE_PREFIXES_MAC):
        matched = match_brave_title(title, brave_keywords)
        if matched:
            return (matched, "brave")
    return None


def should_show_hud_for_window(
    win: Optional[TargetWindowInfo],
    follow_mode: str,
    fg_is_self: bool,
    detail_active: bool,
) -> bool:
    """根据三态跟随模式决定当前胶囊是否应该显示（严格前台联动，切离立即隐藏）"""
    if follow_mode == "always" or detail_active:
        return True
    if win is None or win.is_minimized:
        return False
    if follow_mode == "antigravity_only":
        return bool(win.is_foreground or (fg_is_self and detail_active))
    return bool(win.is_foreground or fg_is_self)


def is_topbar_occluded_by_rects(
    target_rect: tuple[int, int, int, int],
    higher_rects: list[tuple[int, int, int, int]],
    probe_height: int = 34,
) -> bool:
    """判断目标窗口顶栏中段是否被更高 Z-order 的其他实体窗口遮挡"""
    tl, tt, tr, tb = target_rect
    tw = tr - tl
    th = tb - tt
    if tw <= 0 or th <= 0:
        return False

    cx = (tl + tr) // 2
    probe_half_w = min(96, max(36, tw // 8))
    pl = max(tl + 8, cx - probe_half_w)
    pr = min(tr - 8, cx + probe_half_w)
    pt = tt + 3
    pb = min(tb, tt + probe_height)
    probe_w = max(1, pr - pl)
    center_y = (pt + pb) // 2

    for hl, ht, hr, hb in higher_rects:
        if hr <= pl or hl >= pr or hb <= pt or ht >= pb:
            continue
        inter_w = min(pr, hr) - max(pl, hl)
        inter_h = min(pb, hb) - max(pt, ht)
        if inter_h < 8:
            continue
        covers_center = (hl <= cx <= hr) and (ht <= center_y <= hb)
        if covers_center or (inter_w / probe_w >= 0.45):
            return True
    return False


def classify_window_expansion(
    win_rect: tuple[int, int, int, int],
    monitor_rect: Optional[tuple[int, int, int, int]],
    work_rect: Optional[tuple[int, int, int, int]],
    native_maximized: bool = False,
) -> tuple[bool, bool]:
    """跨平台统一判定窗口是否处于 (is_maximized, is_fullscreen)"""
    wl, wt, wr, wb = win_rect
    ww = max(0, wr - wl)
    wh = max(0, wb - wt)
    is_fs = False
    is_max = bool(native_maximized)

    if monitor_rect is not None:
        ml, mt, mr, mb = monitor_rect
        mw = max(1, mr - ml)
        mh = max(1, mb - mt)
        if ww >= mw - 6 and wh >= mh - 6:
            is_fs = True
            is_max = True

    if not is_max and work_rect is not None:
        al, at, ar, ab = work_rect
        aw = max(1, ar - al)
        ah = max(1, ab - at)
        if ww >= aw - 16 and wh >= ah - 24:
            is_max = True

    return is_max, is_fs


def select_macos_target_window(
    win_list: list[dict[str, Any]],
    active_pid: int,
    active_bundle_id: str,
    own_pid: int,
    follow_mode: str = "all_ai",
    preferred_hwnd: int = 0,
    brave_keywords: Optional[dict[str, list[str]]] = None,
    screen_rect_fn: Optional[
        Callable[[int, int], tuple[Optional[tuple[int, int, int, int]], Optional[tuple[int, int, int, int]]]]
    ] = None,
    hidden_pids: Optional[set[int]] = None,
) -> tuple[Optional[TargetWindowInfo], bool]:
    """macOS 端 Z-order 窗口列表统一筛选器（抽离为纯函数以支持双端全量单元测试）"""
    fg_is_self = active_pid == own_pid and active_pid > 0
    candidates: list[TargetWindowInfo] = []
    higher_rects: list[tuple[int, int, int, int]] = []
    seen_active_main = False
    hidden_set = hidden_pids or set()

    def _build_info(
        w: dict[str, Any],
        pid: int,
        owner: str,
        title: str,
        rect: tuple[int, int, int, int],
        classified: tuple[str, str],
        is_fg: bool,
    ) -> TargetWindowInfo:
        x, y, r, b = rect
        width = r - x
        height = b - y
        mon_rect, work_rect = (
            screen_rect_fn(x + width // 2, y + height // 2) if screen_rect_fn else (None, None)
        )
        is_max, is_fs = classify_window_expansion(rect, mon_rect, work_rect, False)
        is_occluded = False if is_fg else is_topbar_occluded_by_rects(rect, higher_rects)
        return TargetWindowInfo(
            left=x,
            top=y,
            right=r,
            bottom=b,
            title=title or owner,
            process_name=owner,
            is_foreground=is_fg,
            is_minimized=False,
            hwnd=int(w.get("kCGWindowNumber") or 0),
            is_physical_px=False,
            is_maximized=is_max,
            is_fullscreen=is_fs,
            is_top_occluded=is_occluded,
            monitor_rect=mon_rect,
            work_rect=work_rect,
            platform_id=classified[0],
            host_kind=classified[1],
        )

    for w in win_list:
        layer = int(w.get("kCGWindowLayer") or 0)
        if layer != 0:
            continue
        alpha = float(w.get("kCGWindowAlpha", 1.0))
        if alpha < 0.15:
            continue
        bounds = w.get("kCGWindowBounds") or {}
        x = int(bounds.get("X", 0))
        y = int(bounds.get("Y", 0))
        width = int(bounds.get("Width", 0))
        height = int(bounds.get("Height", 0))
        if width < 24 or height < 24:
            continue

        pid = int(w.get("kCGWindowOwnerPID") or 0)
        if pid in hidden_set:
            continue
        owner = str(w.get("kCGWindowOwnerName") or "").lower()
        title = str(w.get("kCGWindowName") or "")
        win_num = int(w.get("kCGWindowNumber") or 0)
        rect = (x, y, x + width, y + height)

        is_fg_window = False
        if pid == active_pid and pid > 0 and width >= 420 and height >= 260 and not seen_active_main:
            seen_active_main = True
            is_fg_window = True

        bid = active_bundle_id if pid == active_pid else ""
        classified = (
            classify_target_window(
                owner,
                title=title,
                follow_mode=follow_mode,
                platform_name="darwin",
                bundle_id=bid,
                brave_keywords=brave_keywords,
            )
            if (width >= 420 and height >= 260)
            else None
        )

        # all_ai 与 antigravity_only 模式下：若当前前台不是本 HUD，只跟踪最前方的活跃窗口，切到无关软件立刻隐藏
        if follow_mode in ("all_ai", "antigravity_only") and not fg_is_self:
            if is_fg_window:
                if classified is not None:
                    return _build_info(w, pid, owner, title, rect, classified, True), False
                return None, False
        elif classified is not None:
            candidates.append(_build_info(w, pid, owner, title, rect, classified, is_fg_window))

        if pid != own_pid and pid != 0:
            higher_rects.append(rect)

    if not candidates:
        return None, fg_is_self

    if follow_mode == "all_ai" and fg_is_self and preferred_hwnd:
        for c in candidates:
            if c.hwnd == preferred_hwnd:
                return c, True

    candidates.sort(
        key=lambda w: (
            1 if w.is_foreground else 0,
            0 if w.is_top_occluded else 1,
            1 if (preferred_hwnd and w.hwnd == preferred_hwnd) else 0,
            1 if w.platform_id == "antigravity" else 0,
            w.width * w.height,
        ),
        reverse=True,
    )
    return candidates[0], fg_is_self


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    _dwmapi = ctypes.windll.dwmapi
    _gdi32 = ctypes.windll.gdi32

    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    DWMWA_CLOAKED = 14
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    CLR_INVALID = 0xFFFFFFFF
    GW_HWNDPREV = 3
    GWL_EXSTYLE = -20
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_LAYERED = 0x00080000
    LWA_ALPHA = 0x00000002
    MONITOR_DEFAULTTONEAREST = 2
    HWND_TOPMOST = -1
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    SRCCOPY = 0x00CC0020

    EVENT_SYSTEM_FOREGROUND = 0x0003
    EVENT_SYSTEM_MOVESIZESTART = 0x000A
    EVENT_SYSTEM_MOVESIZEEND = 0x000B
    EVENT_SYSTEM_MINIMIZESTART = 0x0016
    EVENT_SYSTEM_MINIMIZEEND = 0x0017
    EVENT_OBJECT_LOCATIONCHANGE = 0x800B
    EVENT_OBJECT_NAMECHANGE = 0x800C
    OBJID_WINDOW = 0
    WINEVENT_OUTOFCONTEXT = 0x0000
    WINEVENT_SKIPOWNPROCESS = 0x0002

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG),
            ("top", wintypes.LONG),
            ("right", wintypes.LONG),
            ("bottom", wintypes.LONG),
        ]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", _RECT),
            ("rcWork", _RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    _ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _WINEVENTPROC = ctypes.WINFUNCTYPE(
        None,
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.HWND,
        wintypes.LONG,
        wintypes.LONG,
        wintypes.DWORD,
        wintypes.DWORD,
    )

    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.IsZoomed.argtypes = [wintypes.HWND]
    _user32.IsZoomed.restype = wintypes.BOOL
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetWindow.restype = wintypes.HWND
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromWindow.restype = wintypes.HANDLE
    _user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL
    _user32.SetWinEventHook.argtypes = [
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HMODULE,
        _WINEVENTPROC,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    _user32.SetWinEventHook.restype = wintypes.HANDLE
    _user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
    _user32.UnhookWinEvent.restype = wintypes.BOOL
    _user32.GetLayeredWindowAttributes.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.COLORREF),
        ctypes.POINTER(wintypes.BYTE),
        ctypes.POINTER(wintypes.DWORD),
    ]
    _user32.GetLayeredWindowAttributes.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.BitBlt.argtypes = [
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.DWORD,
    ]
    _gdi32.BitBlt.restype = wintypes.BOOL
    _gdi32.GetPixel.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _gdi32.GetPixel.restype = wintypes.COLORREF
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]
    _gdi32.DeleteDC.restype = wintypes.BOOL

    if hasattr(_user32, "GetWindowLongPtrW"):
        _get_window_long = _user32.GetWindowLongPtrW
        _get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
        _get_window_long.restype = ctypes.c_ssize_t
    else:
        _get_window_long = _user32.GetWindowLongW
        _get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
        _get_window_long.restype = wintypes.LONG

    def has_screen_recording_permission() -> bool:
        return True

    def has_accessibility_permission() -> bool:
        return True

    def _get_process_name_win(pid: int) -> str:
        handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = wintypes.DWORD(512)
            if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower()
            return ""
        finally:
            _kernel32.CloseHandle(handle)

    def _is_window_cloaked_win(hwnd: int) -> bool:
        cloaked = wintypes.DWORD(0)
        res = _dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_CLOAKED),
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return res == 0 and int(cloaked.value) != 0

    def _get_window_rect_win(hwnd: int) -> tuple[int, int, int, int]:
        rect = _RECT()
        res = _dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if res == 0 and (rect.right - rect.left) > 0:
            return (rect.left, rect.top, rect.right, rect.bottom)
        _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
        return (rect.left, rect.top, rect.right, rect.bottom)

    def _get_monitor_rects_win(
        hwnd: int,
    ) -> tuple[Optional[tuple[int, int, int, int]], Optional[tuple[int, int, int, int]]]:
        hmon = _user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return None, None
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return None, None
        mon = (mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom)
        wrk = (mi.rcWork.left, mi.rcWork.top, mi.rcWork.right, mi.rcWork.bottom)
        return mon, wrk

    def _get_window_title_win(hwnd: int) -> str:
        length = _user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(wintypes.HWND(hwnd), buf, length + 1)
        return buf.value

    def _is_window_top_occluded_win(
        hwnd: int,
        target_rect: tuple[int, int, int, int],
        own_pid: int,
    ) -> bool:
        higher_rects: list[tuple[int, int, int, int]] = []
        cur = _user32.GetWindow(wintypes.HWND(hwnd), GW_HWNDPREV)
        steps = 0
        while cur and steps < 80:
            steps += 1
            cur_int = int(cur)
            if cur_int != hwnd and _user32.IsWindowVisible(cur) and not _user32.IsIconic(cur):
                pid_val = wintypes.DWORD(0)
                _user32.GetWindowThreadProcessId(cur, ctypes.byref(pid_val))
                pid = int(pid_val.value)
                if pid != 0 and pid != own_pid and not _is_window_cloaked_win(cur_int):
                    ex_style = int(_get_window_long(cur, GWL_EXSTYLE))
                    if not (ex_style & WS_EX_TRANSPARENT):
                        skip_transparent = False
                        if ex_style & WS_EX_LAYERED:
                            ck = wintypes.COLORREF(0)
                            alpha = wintypes.BYTE(255)
                            flags = wintypes.DWORD(0)
                            if _user32.GetLayeredWindowAttributes(
                                cur, ctypes.byref(ck), ctypes.byref(alpha), ctypes.byref(flags)
                            ):
                                if (int(flags.value) & LWA_ALPHA) and int(alpha.value) < 25:
                                    skip_transparent = True
                        if not skip_transparent:
                            hr = _get_window_rect_win(cur_int)
                            hw = hr[2] - hr[0]
                            hh = hr[3] - hr[1]
                            if hw >= 24 and hh >= 24:
                                if (ex_style & WS_EX_TOOLWINDOW) and not _get_window_title_win(cur_int):
                                    pass
                                else:
                                    higher_rects.append(hr)
            cur = _user32.GetWindow(cur, GW_HWNDPREV)
        return is_topbar_occluded_by_rects(target_rect, higher_rects)

    def _sample_topbar_pixel_win(
        left: int,
        top: int,
        width: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
    ) -> Optional[str]:
        """从宿主顶栏空白处采样真实中性背景 RGB（单像素 BitBlt 降开销，避开自身 HUD 矩形及彩色按钮）"""
        if width < 300:
            return None
        sample_y = top + 18
        candidate_xs = [left + int(width * 0.28), left + int(width * 0.68), left + int(width * 0.36)]

        hdc = _user32.GetDC(0)
        if not hdc:
            return None
        mem_dc = 0
        bmp = 0
        old_obj = 0
        try:
            mem_dc = _gdi32.CreateCompatibleDC(hdc)
            bmp = _gdi32.CreateCompatibleBitmap(hdc, 1, 1) if mem_dc else 0
            if mem_dc and bmp:
                old_obj = _gdi32.SelectObject(mem_dc, bmp)
            for cx in candidate_xs:
                if exclude_phys_rect:
                    el, et, er, eb = exclude_phys_rect
                    if el <= cx <= er and et <= sample_y <= eb:
                        continue
                colorref = -1
                if mem_dc and bmp and _gdi32.BitBlt(mem_dc, 0, 0, 1, 1, hdc, cx, sample_y, SRCCOPY):
                    colorref = int(_gdi32.GetPixel(mem_dc, 0, 0))
                if colorref < 0 or colorref == CLR_INVALID:
                    continue
                r = colorref & 0xFF
                g = (colorref >> 8) & 0xFF
                b = (colorref >> 16) & 0xFF
                if max(r, g, b) - min(r, g, b) > 28:
                    continue
                return f"#{r:02X}{g:02X}{b:02X}"
            return None
        finally:
            if mem_dc and old_obj:
                _gdi32.SelectObject(mem_dc, old_obj)
            if bmp:
                _gdi32.DeleteObject(bmp)
            if mem_dc:
                _gdi32.DeleteDC(mem_dc)
            _user32.ReleaseDC(0, hdc)

    def _build_win_info(
        hwnd: int,
        pname: str,
        fg_hwnd: int,
        own_pid: int,
        title: Optional[str] = None,
        platform_id: str = "antigravity",
        host_kind: str = "desktop",
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        check_occlusion: bool = True,
    ) -> Optional[TargetWindowInfo]:
        if not _user32.IsWindow(wintypes.HWND(hwnd)) or not _user32.IsWindowVisible(wintypes.HWND(hwnd)):
            return None
        if _is_window_cloaked_win(hwnd):
            return None

        is_min = bool(_user32.IsIconic(wintypes.HWND(hwnd)))
        left, top, right, bottom = _get_window_rect_win(hwnd)
        if not is_min and ((right - left) < 420 or (bottom - top) < 260):
            return None

        mon_rect, work_rect = _get_monitor_rects_win(hwnd)
        native_max = bool(_user32.IsZoomed(wintypes.HWND(hwnd))) if not is_min else False
        is_max, is_fs = (
            (False, False)
            if is_min
            else classify_window_expansion((left, top, right, bottom), mon_rect, work_rect, native_max)
        )
        is_fg = int(hwnd) == fg_hwnd
        is_occluded = False
        if check_occlusion and not is_min and not is_fg:
            is_occluded = _is_window_top_occluded_win(hwnd, (left, top, right, bottom), own_pid)

        win_title = title if title is not None else _get_window_title_win(hwnd)
        info = TargetWindowInfo(
            left=left,
            top=top,
            right=right,
            bottom=bottom,
            title=win_title,
            process_name=pname,
            is_foreground=is_fg,
            is_minimized=is_min,
            hwnd=int(hwnd),
            is_physical_px=True,
            is_maximized=is_max,
            is_fullscreen=is_fs,
            is_top_occluded=is_occluded,
            monitor_rect=mon_rect,
            work_rect=work_rect,
            platform_id=platform_id,
            host_kind=host_kind,
        )
        if sample_color and not is_min and not is_occluded:
            info.sampled_bg_hex = _sample_topbar_pixel_win(
                info.left, info.top, info.width, exclude_phys_rect=exclude_phys_rect
            )
        return info

    def _inspect_hwnd_classified_win(
        hwnd: int,
        fg_hwnd: int,
        own_pid: int,
        follow_mode: str,
        brave_keywords: Optional[dict[str, list[str]]],
        exclude_phys_rect: Optional[tuple[int, int, int, int]],
        sample_color: bool,
        check_occlusion: bool,
    ) -> Optional[TargetWindowInfo]:
        if not hwnd or not _user32.IsWindow(wintypes.HWND(hwnd)):
            return None
        pid_val = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid_val))
        pid = int(pid_val.value)
        if pid == 0 or pid == own_pid:
            return None
        pname = _get_process_name_win(pid)
        if not pname:
            return None
        title = _get_window_title_win(hwnd)
        classified = classify_target_window(
            pname,
            title=title,
            follow_mode=follow_mode,
            platform_name="win32",
            brave_keywords=brave_keywords,
        )
        if classified is None:
            return None
        return _build_win_info(
            hwnd,
            pname,
            fg_hwnd,
            own_pid,
            title=title,
            platform_id=classified[0],
            host_kind=classified[1],
            exclude_phys_rect=exclude_phys_rect,
            sample_color=sample_color,
            check_occlusion=check_occlusion,
        )

    def inspect_target_window_fast(
        hwnd: int,
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        check_occlusion: bool = True,
        follow_mode: str = "all_ai",
        brave_keywords: Optional[dict[str, list[str]]] = None,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        """已知句柄的 O(1) 极速窗口状态查询（支持多目标与 Brave 标签页标题复检）"""
        fg_hwnd = int(_user32.GetForegroundWindow() or 0)
        fg_pid_val = wintypes.DWORD(0)
        if fg_hwnd:
            _user32.GetWindowThreadProcessId(wintypes.HWND(fg_hwnd), ctypes.byref(fg_pid_val))
        fg_pid = int(fg_pid_val.value)
        fg_is_self = fg_pid == own_pid

        if fg_hwnd and not fg_is_self and fg_pid != 0:
            fg_info = _inspect_hwnd_classified_win(
                fg_hwnd,
                fg_hwnd,
                own_pid,
                follow_mode=follow_mode,
                brave_keywords=brave_keywords,
                exclude_phys_rect=exclude_phys_rect,
                sample_color=sample_color,
                check_occlusion=check_occlusion,
            )
            if fg_info is not None:
                return fg_info, fg_is_self
            if follow_mode == "all_ai":
                return None, fg_is_self

        if not hwnd:
            return None, fg_is_self

        info = _inspect_hwnd_classified_win(
            hwnd,
            fg_hwnd,
            own_pid,
            follow_mode=follow_mode,
            brave_keywords=brave_keywords,
            exclude_phys_rect=exclude_phys_rect,
            sample_color=sample_color,
            check_occlusion=check_occlusion,
        )
        return info, fg_is_self

    def find_target_window(
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        preferred_hwnd: int = 0,
        follow_mode: str = "all_ai",
        brave_keywords: Optional[dict[str, list[str]]] = None,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        """返回 (最佳目标 AI 窗口信息, 当前前台是否为自身 HUD 进程)"""
        fg_hwnd = int(_user32.GetForegroundWindow() or 0)
        fg_pid_val = wintypes.DWORD(0)
        if fg_hwnd:
            _user32.GetWindowThreadProcessId(wintypes.HWND(fg_hwnd), ctypes.byref(fg_pid_val))
        fg_pid = int(fg_pid_val.value)
        fg_is_self = fg_pid == own_pid

        # all_ai 模式下：若当前前台非本 HUD，直接根据前台窗口精确判定，切到普通软件/普通网页立即隐匿
        if follow_mode == "all_ai" and not fg_is_self:
            if not fg_hwnd or fg_pid == 0:
                return None, False
            fg_info = _inspect_hwnd_classified_win(
                fg_hwnd,
                fg_hwnd,
                own_pid,
                follow_mode=follow_mode,
                brave_keywords=brave_keywords,
                exclude_phys_rect=exclude_phys_rect,
                sample_color=sample_color,
                check_occlusion=False,
            )
            return fg_info, False

        # 用户点击胶囊/详表时保持之前吸附的目标窗口
        if follow_mode == "all_ai" and fg_is_self and preferred_hwnd:
            pref_info = _inspect_hwnd_classified_win(
                preferred_hwnd,
                fg_hwnd,
                own_pid,
                follow_mode=follow_mode,
                brave_keywords=brave_keywords,
                exclude_phys_rect=exclude_phys_rect,
                sample_color=sample_color,
                check_occlusion=True,
            )
            if pref_info is not None:
                return pref_info, True

        candidates: list[TargetWindowInfo] = []

        def _cb(hwnd: int, _lparam: int) -> bool:
            if not _user32.IsWindowVisible(wintypes.HWND(hwnd)):
                return True
            pid_val = wintypes.DWORD(0)
            _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid_val))
            pid = int(pid_val.value)
            if pid == own_pid or pid == 0:
                return True

            pname = _get_process_name_win(pid)
            if not pname:
                return True
            title = _get_window_title_win(int(hwnd))
            classified = classify_target_window(
                pname,
                title=title,
                follow_mode=follow_mode,
                platform_name="win32",
                brave_keywords=brave_keywords,
            )
            if classified is None:
                return True

            info = _build_win_info(
                int(hwnd),
                pname,
                fg_hwnd,
                own_pid,
                title=title,
                platform_id=classified[0],
                host_kind=classified[1],
                exclude_phys_rect=None,
                sample_color=False,
                check_occlusion=True,
            )
            if info is not None:
                candidates.append(info)
            return True

        _user32.EnumWindows(_ENUM_PROC(_cb), 0)

        if not candidates:
            return None, fg_is_self

        candidates.sort(
            key=lambda w: (
                1 if w.is_foreground else 0,
                0 if w.is_minimized else 1,
                0 if w.is_top_occluded else 1,
                1 if (preferred_hwnd and w.hwnd == preferred_hwnd) else 0,
                1 if w.platform_id == "antigravity" else 0,
                w.width * w.height,
            ),
            reverse=True,
        )
        best = candidates[0]
        if sample_color and not best.is_minimized and not best.is_top_occluded:
            best.sampled_bg_hex = _sample_topbar_pixel_win(
                best.left, best.top, best.width, exclude_phys_rect=exclude_phys_rect
            )
        return best, fg_is_self

    def find_antigravity_window(
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        preferred_hwnd: int = 0,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        return find_target_window(
            own_pid,
            exclude_phys_rect=exclude_phys_rect,
            sample_color=sample_color,
            preferred_hwnd=preferred_hwnd,
            follow_mode="antigravity_only",
        )

    def inspect_antigravity_window_fast(
        hwnd: int,
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        check_occlusion: bool = True,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        return inspect_target_window_fast(
            hwnd,
            own_pid,
            exclude_phys_rect=exclude_phys_rect,
            sample_color=sample_color,
            check_occlusion=check_occlusion,
            follow_mode="antigravity_only",
        )

    class NativeWindowTracker:
        """Windows 零延迟 WinEvent 实时窗口移动/缩放/前后台/标题变更监听器"""

        def __init__(self) -> None:
            self._hooks: list[int] = []
            self._cb_ref: Optional[object] = None
            self._user_callback: Optional[Callable[[str, int], None]] = None
            self._target_hwnd: int = 0

        def set_target_hwnd(self, hwnd: int) -> None:
            self._target_hwnd = int(hwnd or 0)

        def start(self, callback: Callable[[str, int], None]) -> bool:
            self.stop()
            self._user_callback = callback

            def _win_event_proc(
                _hook: int,
                event: int,
                hwnd: int,
                id_object: int,
                id_child: int,
                _thread: int,
                _time: int,
            ) -> None:
                cb = self._user_callback
                if cb is None:
                    return
                hwnd_int = int(hwnd or 0)
                if event == EVENT_OBJECT_LOCATIONCHANGE:
                    if id_object != OBJID_WINDOW or id_child != 0:
                        return
                    if not hwnd_int or (self._target_hwnd and hwnd_int != self._target_hwnd):
                        return
                    cb("location", hwnd_int)
                elif event == EVENT_OBJECT_NAMECHANGE:
                    if id_object != OBJID_WINDOW or id_child != 0 or not hwnd_int:
                        return
                    fg_now = int(_user32.GetForegroundWindow() or 0)
                    if hwnd_int != self._target_hwnd and hwnd_int != fg_now:
                        return
                    cb("title", hwnd_int)
                elif event == EVENT_SYSTEM_MOVESIZESTART:
                    if hwnd_int and (not self._target_hwnd or hwnd_int == self._target_hwnd):
                        cb("movesize_start", hwnd_int)
                elif event == EVENT_SYSTEM_MOVESIZEEND:
                    if hwnd_int and (not self._target_hwnd or hwnd_int == self._target_hwnd):
                        cb("movesize_end", hwnd_int)
                else:
                    cb("state", hwnd_int)

            self._cb_ref = _WINEVENTPROC(_win_event_proc)
            flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
            ranges = (
                (EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND),
                (EVENT_SYSTEM_MOVESIZESTART, EVENT_SYSTEM_MOVESIZEEND),
                (EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZEEND),
                (EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE),
                (EVENT_OBJECT_NAMECHANGE, EVENT_OBJECT_NAMECHANGE),
            )
            for ev_min, ev_max in ranges:
                h = _user32.SetWinEventHook(ev_min, ev_max, 0, self._cb_ref, 0, 0, flags)
                if h:
                    self._hooks.append(int(h))
            return bool(self._hooks)

        def stop(self) -> None:
            for h in self._hooks:
                try:
                    _user32.UnhookWinEvent(wintypes.HANDLE(h))
                except Exception:
                    pass
            self._hooks.clear()
            self._cb_ref = None
            self._user_callback = None

    def configure_overlay_window(
        win_id: int,
        elevated: bool = False,
        non_activating: bool = False,
    ) -> None:
        """Windows 端：基础悬浮层沿用 Qt 原生策略；二级弹窗(elevated=True)强制 HWND_TOPMOST 防止被父悬浮窗遮挡"""
        if not win_id or not elevated:
            return None
        try:
            _user32.SetWindowPos(
                wintypes.HWND(int(win_id)),
                wintypes.HWND(HWND_TOPMOST),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW,
            )
        except Exception:
            pass
        return None

    def order_overlay_front_no_activate(_win_id: int) -> None:
        return None


elif sys.platform == "darwin":
    _MAC_SCR_PERM_TS: float = 0.0
    _MAC_SCR_PERM_VAL: bool = True

    def has_accessibility_permission() -> bool:
        """只读检测 macOS 辅助功能权限状态（不触发系统弹窗）"""
        try:
            import ctypes

            app_svc = ctypes.cdll.LoadLibrary(
                "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
            )
            app_svc.AXIsProcessTrusted.restype = ctypes.c_bool
            return bool(app_svc.AXIsProcessTrusted())
        except Exception:
            return False
    _MAC_SCR_PERM_VAL: bool = True

    def has_screen_recording_permission() -> bool:
        """探测 macOS 是否已授予屏幕录制权限（10 秒 TTL 缓存，用于读取 Brave 等外部窗口标题）"""
        global _MAC_SCR_PERM_TS, _MAC_SCR_PERM_VAL
        now_ts = time.monotonic()
        if _MAC_SCR_PERM_TS > 0.0 and (now_ts - _MAC_SCR_PERM_TS) < 10.0:
            return _MAC_SCR_PERM_VAL
        try:
            import Quartz

            fn = getattr(Quartz, "CGPreflightScreenCaptureAccess", None)
            val = bool(fn()) if callable(fn) else True
        except Exception:
            val = True
        _MAC_SCR_PERM_TS = now_ts
        _MAC_SCR_PERM_VAL = val
        return val

    def _get_macos_screen_rects(
        cx: int, cy: int
    ) -> tuple[Optional[tuple[int, int, int, int]], Optional[tuple[int, int, int, int]]]:
        """获取 macOS 窗口所在屏幕在 Quartz 左上角坐标系下的 (monitor_rect, work_rect)"""
        try:
            from AppKit import NSScreen

            screens = list(NSScreen.screens() or [])
            if not screens:
                return None, None
            main_h = float(screens[0].frame().size.height)

            best_pair = None
            for scr in screens:
                f = scr.frame()
                vf = scr.visibleFrame()
                mon = (
                    int(round(f.origin.x)),
                    int(round(main_h - (f.origin.y + f.size.height))),
                    int(round(f.origin.x + f.size.width)),
                    int(round(main_h - f.origin.y)),
                )
                wrk = (
                    int(round(vf.origin.x)),
                    int(round(main_h - (vf.origin.y + vf.size.height))),
                    int(round(vf.origin.x + vf.size.width)),
                    int(round(main_h - vf.origin.y)),
                )
                if best_pair is None:
                    best_pair = (mon, wrk)
                if mon[0] <= cx <= mon[2] and mon[1] <= cy <= mon[3]:
                    return mon, wrk
            return best_pair if best_pair is not None else (None, None)
        except Exception:
            return None, None

    def find_target_window(
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        preferred_hwnd: int = 0,
        follow_mode: str = "all_ai",
        brave_keywords: Optional[dict[str, list[str]]] = None,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        """macOS 端使用 Quartz / AppKit 探测多目标 AI 窗口、Brave 标题及全屏/遮挡态"""
        try:
            from AppKit import NSWorkspace
            import Quartz
        except ImportError:
            return None, False

        ws = NSWorkspace.sharedWorkspace()
        active_app = ws.frontmostApplication()
        active_pid = int(active_app.processIdentifier()) if active_app else -1
        active_bundle = str(active_app.bundleIdentifier() or "") if active_app else ""
        hidden_pids = {
            int(a.processIdentifier())
            for a in (ws.runningApplications() or [])
            if a.isHidden()
        }

        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        win_list = list(Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or [])
        return select_macos_target_window(
            win_list=win_list,
            active_pid=active_pid,
            active_bundle_id=active_bundle,
            own_pid=own_pid,
            follow_mode=follow_mode,
            preferred_hwnd=preferred_hwnd,
            brave_keywords=brave_keywords,
            screen_rect_fn=_get_macos_screen_rects,
            hidden_pids=hidden_pids,
        )

    def inspect_target_window_fast(
        hwnd: int,
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        check_occlusion: bool = True,
        follow_mode: str = "all_ai",
        brave_keywords: Optional[dict[str, list[str]]] = None,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        return find_target_window(
            own_pid,
            exclude_phys_rect=exclude_phys_rect,
            sample_color=sample_color,
            preferred_hwnd=hwnd,
            follow_mode=follow_mode,
            brave_keywords=brave_keywords,
        )

    def find_antigravity_window(
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        preferred_hwnd: int = 0,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        return find_target_window(
            own_pid,
            exclude_phys_rect=exclude_phys_rect,
            sample_color=sample_color,
            preferred_hwnd=preferred_hwnd,
            follow_mode="antigravity_only",
        )

    def inspect_antigravity_window_fast(
        hwnd: int,
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        check_occlusion: bool = True,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        return inspect_target_window_fast(
            hwnd,
            own_pid,
            exclude_phys_rect=exclude_phys_rect,
            sample_color=sample_color,
            check_occlusion=check_occlusion,
            follow_mode="antigravity_only",
        )

    class NativeWindowTracker:
        """macOS 端追踪适配层（前后台/隐藏/Space/休眠唤醒通知 + 控制器自适应高刷巡检）"""

        def __init__(self) -> None:
            self._target_hwnd: int = 0
            self._observers: list[object] = []
            self._user_callback: Optional[Callable[[str, int], None]] = None

        def set_target_hwnd(self, hwnd: int) -> None:
            self._target_hwnd = int(hwnd or 0)

        def start(self, callback: Callable[[str, int], None]) -> bool:
            self.stop()
            self._user_callback = callback
            try:
                import AppKit

                nc = AppKit.NSWorkspace.sharedWorkspace().notificationCenter()
                event_names = [
                    ("NSWorkspaceDidActivateApplicationNotification", "state"),
                    ("NSWorkspaceDidDeactivateApplicationNotification", "state"),
                    ("NSWorkspaceDidHideApplicationNotification", "state"),
                    ("NSWorkspaceDidUnhideApplicationNotification", "state"),
                    ("NSWorkspaceDidLaunchApplicationNotification", "state"),
                    ("NSWorkspaceDidTerminateApplicationNotification", "state"),
                    ("NSWorkspaceActiveSpaceDidChangeNotification", "space"),
                    ("NSWorkspaceDidWakeNotification", "wake"),
                    ("NSWorkspaceScreensDidWakeNotification", "wake"),
                ]
                for attr_name, ev_kind in event_names:
                    notif = getattr(AppKit, attr_name, None)
                    if notif is None:
                        continue

                    def _handler(_note: object, kind_val: str = ev_kind) -> None:
                        cb = self._user_callback
                        if cb is not None:
                            cb(kind_val, 0)

                    obs = nc.addObserverForName_object_queue_usingBlock_(
                        notif,
                        None,
                        None,
                        _handler,
                    )
                    if obs is not None:
                        self._observers.append(obs)
            except Exception:
                self._observers.clear()
            # 返回 False 以保留控制器 75ms/160ms 自适应巡检，同步捕捉拖拽与分屏尺寸变化
            return False

        def stop(self) -> None:
            if self._observers:
                try:
                    from AppKit import NSWorkspace

                    nc = NSWorkspace.sharedWorkspace().notificationCenter()
                    for obs in self._observers:
                        try:
                            nc.removeObserver_(obs)
                        except Exception:
                            pass
                except Exception:
                    pass
                self._observers.clear()
            self._user_callback = None

    def _is_macos_cocoa_gui_active() -> bool:
        """确认当前处于真实 macOS Cocoa 桌面图形环境（避免 offscreen/minimal 测试触发无效 NSView 指针）"""
        qpa = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
        if qpa in ("offscreen", "minimal", "vnc"):
            return False
        try:
            from PySide6.QtGui import QGuiApplication

            app = QGuiApplication.instance()
            if app is not None and QGuiApplication.platformName() != "cocoa":
                return False
        except Exception:
            pass
        return True

    def configure_overlay_window(
        win_id: int,
        elevated: bool = False,
        non_activating: bool = False,
    ) -> None:
        """macOS 下允许 HUD 悬浮窗及二级弹窗跨 Space/全屏跟随，且小胶囊永不失活隐身、永不抢焦点"""
        if not win_id or not _is_macos_cocoa_gui_active():
            return
        try:
            import objc
            import AppKit

            ns_view = objc.objc_object(c_void_p=int(win_id))
            ns_win = ns_view.window() if ns_view is not None else None
            if ns_win is None:
                return

            if hasattr(ns_win, "setHidesOnDeactivate_"):
                ns_win.setHidesOnDeactivate_(False)
            if hasattr(ns_win, "setCanHide_"):
                ns_win.setCanHide_(False)
            if hasattr(ns_win, "setExcludedFromWindowsMenu_"):
                ns_win.setExcludedFromWindowsMenu_(True)

            behavior = (
                AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
            )
            stationary = getattr(AppKit, "NSWindowCollectionBehaviorStationary", 0)
            if stationary:
                behavior |= stationary
            ns_win.setCollectionBehavior_(behavior)

            if elevated:
                level = getattr(
                    AppKit,
                    "NSPopUpMenuWindowLevel",
                    AppKit.NSFloatingWindowLevel + 1,
                )
                ns_win.setLevel_(level)
                AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
                ns_win.makeKeyAndOrderFront_(None)
            else:
                if non_activating:
                    mask_non_act = getattr(AppKit, "NSWindowStyleMaskNonactivatingPanel", 1 << 7)
                    try:
                        ns_win.setStyleMask_(int(ns_win.styleMask()) | int(mask_non_act))
                    except Exception:
                        pass
                    if hasattr(ns_win, "setFloatingPanel_"):
                        ns_win.setFloatingPanel_(True)
                    if hasattr(ns_win, "setBecomesKeyOnlyIfNeeded_"):
                        ns_win.setBecomesKeyOnlyIfNeeded_(True)
                ns_win.setLevel_(AppKit.NSFloatingWindowLevel)
        except Exception:
            pass

    def order_overlay_front_no_activate(win_id: int) -> None:
        """macOS 下在不抢占前台应用焦点的前提下，将纯小胶囊置于最前"""
        if not win_id or not _is_macos_cocoa_gui_active():
            return
        try:
            import objc

            ns_view = objc.objc_object(c_void_p=int(win_id))
            ns_win = ns_view.window() if ns_view is not None else None
            if ns_win is not None:
                if hasattr(ns_win, "setHidesOnDeactivate_"):
                    ns_win.setHidesOnDeactivate_(False)
                if hasattr(ns_win, "orderFrontRegardless"):
                    ns_win.orderFrontRegardless()
        except Exception:
            pass


else:
    def has_screen_recording_permission() -> bool:
        return True

    def has_accessibility_permission() -> bool:
        return True

    def find_target_window(
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        preferred_hwnd: int = 0,
        follow_mode: str = "all_ai",
        brave_keywords: Optional[dict[str, list[str]]] = None,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        return None, False

    def inspect_target_window_fast(
        hwnd: int,
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        check_occlusion: bool = True,
        follow_mode: str = "all_ai",
        brave_keywords: Optional[dict[str, list[str]]] = None,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        return None, False

    def find_antigravity_window(
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        preferred_hwnd: int = 0,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        return None, False

    def inspect_antigravity_window_fast(
        hwnd: int,
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        check_occlusion: bool = True,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        return None, False

    class NativeWindowTracker:
        def set_target_hwnd(self, _hwnd: int) -> None:
            return None

        def start(self, _callback: Callable[[str, int], None]) -> bool:
            return False

        def stop(self) -> None:
            return None

    def configure_overlay_window(
        _win_id: int,
        elevated: bool = False,
        non_activating: bool = False,
    ) -> None:
        return None

    def order_overlay_front_no_activate(_win_id: int) -> None:
        return None
