"""跨平台开机自启管理（Windows 注册表 + macOS LaunchAgent）"""
from __future__ import annotations

import plistlib
import sys
from pathlib import Path

APP_KEY = "AntigravityQuotaHUD"
MAC_LABEL = "com.antigravity.quotahud"


def _launch_command_parts() -> list[str]:
    """构建开机自启命令（兼容源码运行与打包后的二进制）"""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    entry = Path(__file__).resolve().parent.parent / "run_hud.py"
    if sys.platform == "win32":
        pyw = Path(sys.executable).with_name("pythonw.exe")
        python_bin = str(pyw) if pyw.exists() else sys.executable
        return [python_bin, str(entry)]
    return [sys.executable, str(entry)]


def is_autostart_enabled() -> bool:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_READ,
            ) as key:
                winreg.QueryValueEx(key, APP_KEY)
                return True
        except OSError:
            return False
    elif sys.platform == "darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / f"{MAC_LABEL}.plist"
        return plist.exists()
    return False


def set_autostart(enabled: bool) -> bool:
    """设置开机自启，返回是否操作成功"""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                if enabled:
                    parts = _launch_command_parts()
                    cmd = " ".join(f'"{p}"' for p in parts)
                    winreg.SetValueEx(key, APP_KEY, 0, winreg.REG_SZ, cmd)
                else:
                    try:
                        winreg.DeleteValue(key, APP_KEY)
                    except FileNotFoundError:
                        pass
            return True
        except OSError:
            return False
    elif sys.platform == "darwin":
        try:
            agents_dir = Path.home() / "Library" / "LaunchAgents"
            agents_dir.mkdir(parents=True, exist_ok=True)
            plist = agents_dir / f"{MAC_LABEL}.plist"
            if enabled:
                data = {
                    "Label": MAC_LABEL,
                    "ProgramArguments": _launch_command_parts(),
                    "RunAtLoad": True,
                    "KeepAlive": False,
                    "EnvironmentVariables": {
                        "PATH": f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
                    },
                }
                with plist.open("wb") as f:
                    plistlib.dump(data, f)
            else:
                if plist.exists():
                    plist.unlink()
            return True
        except OSError:
            return False
    return False
