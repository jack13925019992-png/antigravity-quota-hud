"""跨平台窗口融合吸附探测、顶栏遮挡判定与实时事件追踪引擎（Windows Win32/GDI + macOS Quartz/AppKit）"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass
class TargetWindowInfo:
    """被吸附的 Antigravity 主窗口信息"""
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

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


TARGET_PROC_NAMES_WIN = {"antigravity.exe", "antigravity ide.exe"}
TARGET_APP_NAMES_MAC = {"antigravity", "antigravity ide"}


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

    EVENT_SYSTEM_FOREGROUND = 0x0003
    EVENT_SYSTEM_MOVESIZESTART = 0x000A
    EVENT_SYSTEM_MOVESIZEEND = 0x000B
    EVENT_SYSTEM_MINIMIZESTART = 0x0016
    EVENT_SYSTEM_MINIMIZEEND = 0x0017
    EVENT_OBJECT_LOCATIONCHANGE = 0x800B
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

    if hasattr(_user32, "GetWindowLongPtrW"):
        _get_window_long = _user32.GetWindowLongPtrW
        _get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
        _get_window_long.restype = ctypes.c_ssize_t
    else:
        _get_window_long = _user32.GetWindowLongW
        _get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
        _get_window_long.restype = wintypes.LONG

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
                                # 跳过无标题的隐形系统工具窗，保留真实应用弹窗/主窗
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
        """从宿主顶栏空白处采样真实中性背景 RGB（避开自身 HUD 矩形及彩色按钮）"""
        if width < 300:
            return None
        sample_y = top + 18
        candidate_xs = [left + int(width * 0.28), left + int(width * 0.68), left + int(width * 0.36)]

        hdc = _user32.GetDC(0)
        if not hdc:
            return None
        try:
            for cx in candidate_xs:
                if exclude_phys_rect:
                    el, et, er, eb = exclude_phys_rect
                    if el <= cx <= er and et <= sample_y <= eb:
                        continue
                colorref = int(_gdi32.GetPixel(hdc, cx, sample_y))
                if colorref < 0 or colorref == CLR_INVALID:
                    continue
                r = colorref & 0xFF
                g = (colorref >> 8) & 0xFF
                b = (colorref >> 16) & 0xFF
                # 过滤高饱和彩色图标/按钮，仅接受低饱和顶栏表面底色
                if max(r, g, b) - min(r, g, b) > 28:
                    continue
                return f"#{r:02X}{g:02X}{b:02X}"
            return None
        finally:
            _user32.ReleaseDC(0, hdc)

    def _build_win_info(
        hwnd: int,
        pname: str,
        fg_hwnd: int,
        own_pid: int,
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

        info = TargetWindowInfo(
            left=left,
            top=top,
            right=right,
            bottom=bottom,
            title=_get_window_title_win(hwnd),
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
        )
        if sample_color and not is_min and not is_occluded:
            info.sampled_bg_hex = _sample_topbar_pixel_win(
                info.left, info.top, info.width, exclude_phys_rect=exclude_phys_rect
            )
        return info

    def inspect_antigravity_window_fast(
        hwnd: int,
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        check_occlusion: bool = True,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        """已知句柄的 O(1) 极速窗口状态查询（窗口拖动/缩放每帧零卡顿同步）"""
        fg_hwnd = int(_user32.GetForegroundWindow() or 0)
        fg_pid_val = wintypes.DWORD(0)
        if fg_hwnd:
            _user32.GetWindowThreadProcessId(wintypes.HWND(fg_hwnd), ctypes.byref(fg_pid_val))
        fg_pid = int(fg_pid_val.value)
        fg_is_self = fg_pid == own_pid

        # 如果前台已切换到另一个 Antigravity 窗口，立即切换追踪目标
        if fg_hwnd and fg_hwnd != hwnd and not fg_is_self and fg_pid != 0:
            fg_pname = _get_process_name_win(fg_pid)
            if fg_pname in TARGET_PROC_NAMES_WIN:
                fg_info = _build_win_info(
                    fg_hwnd,
                    fg_pname,
                    fg_hwnd,
                    own_pid,
                    exclude_phys_rect=exclude_phys_rect,
                    sample_color=sample_color,
                    check_occlusion=check_occlusion,
                )
                if fg_info is not None:
                    return fg_info, fg_is_self

        if not hwnd or not _user32.IsWindow(wintypes.HWND(hwnd)):
            return None, fg_is_self

        pid_val = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid_val))
        pid = int(pid_val.value)
        if pid == 0 or pid == own_pid:
            return None, fg_is_self
        pname = _get_process_name_win(pid)
        if pname not in TARGET_PROC_NAMES_WIN:
            return None, fg_is_self

        info = _build_win_info(
            hwnd,
            pname,
            fg_hwnd,
            own_pid,
            exclude_phys_rect=exclude_phys_rect,
            sample_color=sample_color,
            check_occlusion=check_occlusion,
        )
        return info, fg_is_self

    def find_antigravity_window(
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        preferred_hwnd: int = 0,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        """返回 (最佳 Antigravity 窗口信息, 当前前台是否为自身 HUD 进程)"""
        fg_hwnd = int(_user32.GetForegroundWindow() or 0)
        fg_pid_val = wintypes.DWORD(0)
        if fg_hwnd:
            _user32.GetWindowThreadProcessId(wintypes.HWND(fg_hwnd), ctypes.byref(fg_pid_val))
        fg_is_self = int(fg_pid_val.value) == own_pid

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
            if pname not in TARGET_PROC_NAMES_WIN:
                return True

            info = _build_win_info(
                int(hwnd),
                pname,
                fg_hwnd,
                own_pid,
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
                1 if w.process_name == "antigravity.exe" else 0,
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

    class NativeWindowTracker:
        """Windows 零延迟 WinEvent 实时窗口移动/缩放/前后台监听器"""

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
                (EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_MINIMIZEEND),
                (EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE),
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

    def configure_overlay_window(_win_id: int) -> None:
        """Windows 端使用 Qt 原生 Tool + WA_ShowWithoutActivating 即可稳定协同"""
        return None


elif sys.platform == "darwin":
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

    def find_antigravity_window(
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        preferred_hwnd: int = 0,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        """macOS 端使用 Quartz / AppKit 探测 Antigravity 主窗口、全屏态及 Z-order 遮挡（缺 pyobjc 优雅降级）"""
        try:
            from AppKit import NSWorkspace
            import Quartz
        except ImportError:
            return None, False

        active_app = NSWorkspace.sharedWorkspace().frontmostApplication()
        active_pid = int(active_app.processIdentifier()) if active_app else -1
        fg_is_self = active_pid == own_pid

        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        win_list = list(Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or [])

        candidates: list[TargetWindowInfo] = []
        higher_rects: list[tuple[int, int, int, int]] = []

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
            owner = str(w.get("kCGWindowOwnerName") or "").lower()
            rect = (x, y, x + width, y + height)

            if owner in TARGET_APP_NAMES_MAC and width >= 420 and height >= 260:
                mon_rect, work_rect = _get_macos_screen_rects(x + width // 2, y + height // 2)
                is_max, is_fs = classify_window_expansion(rect, mon_rect, work_rect, False)
                is_fg = pid == active_pid
                is_occluded = False if is_fg else is_topbar_occluded_by_rects(rect, higher_rects)
                candidates.append(
                    TargetWindowInfo(
                        left=x,
                        top=y,
                        right=x + width,
                        bottom=y + height,
                        title=str(w.get("kCGWindowName") or owner),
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
                    )
                )

            if pid != own_pid and pid != 0:
                higher_rects.append(rect)

        if not candidates:
            return None, fg_is_self

        candidates.sort(
            key=lambda w: (
                1 if w.is_foreground else 0,
                0 if w.is_top_occluded else 1,
                1 if (preferred_hwnd and w.hwnd == preferred_hwnd) else 0,
                w.width * w.height,
            ),
            reverse=True,
        )
        return candidates[0], fg_is_self

    def inspect_antigravity_window_fast(
        hwnd: int,
        own_pid: int,
        exclude_phys_rect: Optional[tuple[int, int, int, int]] = None,
        sample_color: bool = False,
        check_occlusion: bool = True,
    ) -> tuple[Optional[TargetWindowInfo], bool]:
        return find_antigravity_window(
            own_pid,
            exclude_phys_rect=exclude_phys_rect,
            sample_color=sample_color,
            preferred_hwnd=hwnd,
        )

    class NativeWindowTracker:
        """macOS 端追踪适配层（配合控制器动态帧率平滑追踪）"""

        def __init__(self) -> None:
            self._target_hwnd: int = 0

        def set_target_hwnd(self, hwnd: int) -> None:
            self._target_hwnd = int(hwnd or 0)

        def start(self, _callback: Callable[[str, int], None]) -> bool:
            return False

        def stop(self) -> None:
            return None

    def configure_overlay_window(win_id: int) -> None:
        """macOS 下允许 HUD 悬浮窗跟随进入全屏 Space 并保持浮在顶栏之上"""
        if not win_id:
            return
        try:
            import objc
            from AppKit import (
                NSFloatingWindowLevel,
                NSWindowCollectionBehaviorCanJoinAllSpaces,
                NSWindowCollectionBehaviorFullScreenAuxiliary,
            )

            ns_view = objc.objc_object(c_void_p=int(win_id))
            ns_win = ns_view.window() if ns_view is not None else None
            if ns_win is not None:
                behavior = (
                    NSWindowCollectionBehaviorCanJoinAllSpaces
                    | NSWindowCollectionBehaviorFullScreenAuxiliary
                )
                ns_win.setCollectionBehavior_(behavior)
                ns_win.setLevel_(NSFloatingWindowLevel)
        except Exception:
            pass


else:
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

    def configure_overlay_window(_win_id: int) -> None:
        return None
