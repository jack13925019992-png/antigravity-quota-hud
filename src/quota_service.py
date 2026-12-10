"""官方零消耗 Antigravity 配额数据引擎（兼容 Windows 与 macOS，支持 Stale-While-Revalidate 保鲜容错）"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import get_app_data_dir


@dataclass
class QuotaBucket:
    id: str
    name: str
    window: str  # "5h" | "weekly" | other
    remaining_pct: float  # 精确到 0.1%
    used_pct: float       # 精确到 0.1%
    reset_time_utc: Optional[datetime] = None
    description: str = ""
    # 对比上次刷新和本次会话启动的变化量（负数表示消耗，正数表示重置恢复）
    delta_last: float = 0.0
    delta_session: float = 0.0

    def remaining_seconds(self, now_utc: Optional[datetime] = None) -> Optional[int]:
        if not self.reset_time_utc or self.reset_time_utc.year <= 1971:
            return None
        now = now_utc or datetime.now(timezone.utc)
        diff = int((self.reset_time_utc - now).total_seconds())
        return max(0, diff)

    def format_countdown_short(self, now_utc: Optional[datetime] = None) -> str:
        secs = self.remaining_seconds(now_utc)
        if secs is None:
            return "未触发" if self.remaining_pct >= 99.9 else "--"
        if secs == 0:
            return "即将重置"
        days, rem = divmod(secs, 86400)
        hours, rem = divmod(rem, 3600)
        minutes = rem // 60
        if days > 0:
            return f"{days}d{hours:02d}h"
        if hours > 0:
            return f"{hours}h{minutes:02d}m"
        return f"{minutes}m"

    def format_reset_local(self, now_utc: Optional[datetime] = None) -> str:
        if not self.reset_time_utc or self.reset_time_utc.year <= 1971:
            return "满额待使用"
        local_dt = self.reset_time_utc.astimezone()
        now_local = (now_utc or datetime.now(timezone.utc)).astimezone()
        day_diff = (local_dt.date() - now_local.date()).days
        hhmm = local_dt.strftime("%H:%M")
        if day_diff == 0:
            return f"今天 {hhmm}"
        if day_diff == 1:
            return f"明天 {hhmm}"
        return local_dt.strftime("%m-%d %H:%M")


@dataclass
class QuotaGroup:
    name: str
    description: str
    buckets: list[QuotaBucket] = field(default_factory=list)

    @property
    def short_name(self) -> str:
        low = self.name.lower()
        if "gemini" in low:
            return "Gemini"
        if "claude" in low or "gpt" in low:
            return "Claude/GPT"
        return self.name

    @property
    def keyword(self) -> str:
        low = self.name.lower()
        if "gemini" in low:
            return "gemini"
        if "claude" in low or "gpt" in low:
            return "claude"
        parts = low.split()
        return parts[0] if parts else low

    def get_bucket(self, window: str) -> Optional[QuotaBucket]:
        for b in self.buckets:
            if b.window.lower() == window.lower():
                return b
        return None


@dataclass
class QuotaSnapshot:
    ok: bool
    fetched_at: datetime
    groups: list[QuotaGroup] = field(default_factory=list)
    error: str = ""
    agy_path: str = ""
    stale: bool = False
    consecutive_failures: int = 0
    platform_id: str = "antigravity"
    provider_name: str = "Antigravity"
    is_estimated: bool = False
    needs_config: bool = False
    hint: str = ""

    def find_primary_group(self, keyword: str = "gemini") -> Optional[QuotaGroup]:
        kw = keyword.lower().strip()
        for g in self.groups:
            if kw and kw in g.name.lower():
                return g
        return self.groups[0] if self.groups else None


def _ensure_no_browser_shim_dir() -> Optional[str]:
    """在 POSIX 环境创建拦截 open / xdg-open 的本地桩目录，防止子进程静默拉起浏览器"""
    if sys.platform == "win32":
        return None
    try:
        shim_dir = get_app_data_dir() / "no_browser_bin"
        shim_dir.mkdir(parents=True, exist_ok=True)
        script_body = "#!/bin/sh\nexit 1\n"
        for tool_name in ("open", "xdg-open"):
            shim_path = shim_dir / tool_name
            if not shim_path.exists() or shim_path.read_text(encoding="utf-8") != script_body:
                shim_path.write_text(script_body, encoding="utf-8")
            os.chmod(shim_path, 0o755)
        return str(shim_dir)
    except OSError as exc:
        logging.warning("Failed to prepare no_browser_bin shim dir: %s", exc)
        return None


def _build_non_interactive_env() -> dict[str, str]:
    """构造非交互、禁自动更新、禁拉起浏览器的子进程环境变量"""
    env = os.environ.copy()
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    env["NO_BROWSER"] = "1"
    env["BROWSER"] = "disabled" if sys.platform == "win32" else "/usr/bin/false"
    env["CI"] = "1"
    env.setdefault("SSH_CONNECTION", "127.0.0.1 0 127.0.0.1 0")

    shim_dir = _ensure_no_browser_shim_dir()
    if shim_dir:
        old_path = env.get("PATH", "")
        parts = [p for p in old_path.split(os.pathsep) if p]
        if not parts or parts[0] != shim_dir:
            env["PATH"] = os.pathsep.join([shim_dir, *parts]) if parts else shim_dir
    return env


def find_agy_binary() -> Optional[str]:
    """跨平台定位官方 Antigravity CLI (agy)"""
    candidates: list[Path] = []
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            candidates.append(Path(local_app) / "agy" / "bin" / "agy.exe")
        candidates.append(Path.home() / ".local" / "bin" / "agy.exe")
    else:
        candidates.extend([
            Path("/opt/homebrew/bin/agy"),
            Path("/usr/local/bin/agy"),
            Path.home() / ".local" / "bin" / "agy",
            Path.home() / ".agy" / "bin" / "agy",
        ])

    for c in candidates:
        if c.is_file():
            return str(c)

    found = shutil.which("agy")
    if found:
        return found
    return None


def _parse_iso_utc(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        cleaned = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


class QuotaTracker:
    """带会话基线、单次增量追踪与保鲜容错状态的配额采集器"""

    def __init__(self) -> None:
        self._baseline: dict[str, float] = {}
        self._previous: dict[str, float] = {}
        self._last_good: Optional[QuotaSnapshot] = None
        self._consecutive_failures: int = 0

    @property
    def last_good(self) -> Optional[QuotaSnapshot]:
        return self._last_good

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    def _fail(self, now: datetime, error: str, agy_path: str = "") -> QuotaSnapshot:
        self._consecutive_failures += 1
        return QuotaSnapshot(
            ok=False,
            fetched_at=now,
            error=error,
            agy_path=agy_path,
            stale=False,
            consecutive_failures=self._consecutive_failures,
        )

    def build_stale_fallback(self, error: str) -> Optional[QuotaSnapshot]:
        """当存在历史有效数据时构造保鲜降级快照（不清空血条、不闪红惊扰）"""
        good = self._last_good
        if good is None:
            return None
        return QuotaSnapshot(
            ok=True,
            fetched_at=good.fetched_at,
            groups=good.groups,
            error=error,
            agy_path=good.agy_path,
            stale=True,
            consecutive_failures=self._consecutive_failures,
        )

    def fetch(self) -> QuotaSnapshot:
        now = datetime.now(timezone.utc)
        agy = find_agy_binary()
        if not agy:
            return self._fail(now, "未找到官方 agy CLI，请先安装 Antigravity CLI")

        kwargs: dict = {
            "stdin": subprocess.DEVNULL,
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 25,
            "env": _build_non_interactive_env(),
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            proc = subprocess.run(
                [agy, "-p", "/usage", "--output-format", "json", "--print-timeout", "18s"],
                **kwargs,
            )
        except subprocess.TimeoutExpired:
            return self._fail(now, "查询超时，点击刷新重试", agy_path=agy)
        except OSError as exc:
            return self._fail(now, f"启动 agy 失败: {exc}", agy_path=agy)

        raw_out = (proc.stdout or "").strip()
        raw_err = (proc.stderr or "").strip()
        if proc.returncode != 0 or not raw_out:
            combined_low = f"{raw_err}\n{raw_out}".lower()
            if any(
                kw in combined_low
                for kw in (
                    "oauth-callback",
                    "accounts.google.com",
                    "failed to open browser",
                    "authorization code",
                )
            ):
                return self._fail(
                    now,
                    "读取失败: 登录态校验异常（已阻止弹出浏览器）",
                    agy_path=agy,
                )
            err_msg = raw_err[:120] or f"退出码 {proc.returncode}"
            return self._fail(now, f"读取失败: {err_msg}", agy_path=agy)

        start = raw_out.find("{")
        end = raw_out.rfind("}")
        if start < 0 or end <= start:
            return self._fail(now, "返回格式异常", agy_path=agy)

        try:
            payload = json.loads(raw_out[start : end + 1])
        except json.JSONDecodeError as exc:
            return self._fail(now, f"JSON 解析失败: {exc}", agy_path=agy)

        if payload.get("status") != "SUCCESS":
            return self._fail(now, "未登录或官方接口返回失败", agy_path=agy)

        cmd = payload.get("command") or {}
        if cmd.get("name") != "usage":
            return self._fail(now, "非 /usage 响应", agy_path=agy)

        raw_groups = (cmd.get("data") or {}).get("groups") or []
        groups: list[QuotaGroup] = []
        current_values: dict[str, float] = {}

        for g in raw_groups:
            g_name = str(g.get("name") or "Unknown")
            g_desc = str(g.get("description") or "")
            buckets: list[QuotaBucket] = []

            for b in g.get("buckets") or []:
                if b.get("disabled"):
                    continue
                frac = b.get("remaining_fraction")
                if frac is None:
                    continue
                frac_f = max(0.0, min(1.0, float(frac)))
                rem_pct = round(frac_f * 100.0, 1)
                used_pct = round(max(0.0, 100.0 - rem_pct), 1)
                b_id = str(b.get("id") or f"{g_name}:{b.get('window', '')}")
                b_win = str(b.get("window") or "")

                current_values[b_id] = rem_pct
                if b_id not in self._baseline:
                    self._baseline[b_id] = rem_pct

                prev_val = self._previous.get(b_id, rem_pct)
                delta_last = round(rem_pct - prev_val, 1)
                delta_session = round(rem_pct - self._baseline[b_id], 1)

                buckets.append(
                    QuotaBucket(
                        id=b_id,
                        name=str(b.get("name") or b_win),
                        window=b_win,
                        remaining_pct=rem_pct,
                        used_pct=used_pct,
                        reset_time_utc=_parse_iso_utc(str(b.get("reset_time") or "")),
                        description=str(b.get("description") or ""),
                        delta_last=delta_last,
                        delta_session=delta_session,
                    )
                )

            order = {"5h": 0, "weekly": 1}
            buckets.sort(key=lambda item: order.get(item.window.lower(), 9))
            if buckets:
                groups.append(QuotaGroup(name=g_name, description=g_desc, buckets=buckets))

        self._previous.update(current_values)
        self._consecutive_failures = 0
        snap = QuotaSnapshot(
            ok=True,
            fetched_at=now,
            groups=groups,
            agy_path=agy,
            stale=False,
            consecutive_failures=0,
        )
        self._last_good = snap
        return snap
