"""跨平台窗口融合吸附探测引擎（Windows Win32 API + macOS Quartz/AppKit）"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Optional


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

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


TARGET_PROC_NAMES_WIN = {"antigravity.exe", "antigravity ide.exe"}
TARGET_APP_NAMES_MAC = {"antigravity", "antigravity ide"}


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    _dwmapi = ctypes.windll.dwmapi

    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG),
            ("top", wintypes.LONG),
            ("right", wintypes.LONG),
            ("bottom", wintypes.LONG),
        ]

    _ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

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

    def _get_window_title_win(hwnd: int) -> str:
        length = _user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(wintypes.HWND(hwnd), buf, length + 1)
        return buf.value

    def find_antigravity_window(own_pid: int) -> tuple[Optional[TargetWindowInfo], bool]:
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

            is_min = bool(_user32.IsIconic(wintypes.HWND(hwnd)))
            left, top, right, bottom = _get_window_rect_win(hwnd)
            if not is_min and ((right - left) < 420 or (bottom - top) < 260):
                return True

            title = _get_window_title_win(hwnd)
            candidates.append(
                TargetWindowInfo(
                    left=left,
                    top=top,
                    right=right,
                    bottom=bottom,
                    title=title,
                    process_name=pname,
                    is_foreground=(int(hwnd) == fg_hwnd),
                    is_minimized=is_min,
                    hwnd=int(hwnd),
                    is_physical_px=True,
                )
            )
            return True

        _user32.EnumWindows(_ENUM_PROC(_cb), 0)

        if not candidates:
            return None, fg_is_self

        candidates.sort(
            key=lambda w: (
                1 if w.is_foreground else 0,
                0 if w.is_minimized else 1,
                1 if w.process_name == "antigravity.exe" else 0,
                w.width * w.height,
            ),
            reverse=True,
        )
        return candidates[0], fg_is_self

elif sys.platform == "darwin":
    def find_antigravity_window(own_pid: int) -> tuple[Optional[TargetWindowInfo], bool]:
        """macOS 端使用 Quartz / AppKit 探测 Antigravity 主窗口（缺少 pyobjc 时优雅降级）"""
        try:
            from AppKit import NSWorkspace
            import Quartz
        except ImportError:
            return None, False

        active_app = NSWorkspace.sharedWorkspace().frontmostApplication()
        active_pid = int(active_app.processIdentifier()) if active_app else -1
        fg_is_self = active_pid == own_pid

        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        win_list = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []

        candidates: list[TargetWindowInfo] = []
        for w in win_list:
            owner = str(w.get("kCGWindowOwnerName") or "").lower()
            if owner not in TARGET_APP_NAMES_MAC:
                continue
            if int(w.get("kCGWindowLayer") or 0) != 0:
                continue
            bounds = w.get("kCGWindowBounds") or {}
            x = int(bounds.get("X", 0))
            y = int(bounds.get("Y", 0))
            width = int(bounds.get("Width", 0))
            height = int(bounds.get("Height", 0))
            if width < 420 or height < 260:
                continue
            pid = int(w.get("kCGWindowOwnerPID") or 0)
            candidates.append(
                TargetWindowInfo(
                    left=x,
                    top=y,
                    right=x + width,
                    bottom=y + height,
                    title=str(w.get("kCGWindowName") or owner),
                    process_name=owner,
                    is_foreground=(pid == active_pid),
                    is_minimized=False,
                    hwnd=int(w.get("kCGWindowNumber") or 0),
                    is_physical_px=False,
                )
            )

        if not candidates:
            return None, fg_is_self

        candidates.sort(
            key=lambda w: (1 if w.is_foreground else 0, w.width * w.height),
            reverse=True,
        )
        return candidates[0], fg_is_self

else:
    def find_antigravity_window(own_pid: int) -> tuple[Optional[TargetWindowInfo], bool]:
        return None, False
