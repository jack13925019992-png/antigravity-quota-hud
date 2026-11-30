"""Claude 只读配额采集插件（严格 ≥60s 节流 + 401/403/429 熔断保护 + 零写入官网客户端）"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from ..config import get_provider_secrets_path
from ..quota_service import QuotaBucket, QuotaGroup, QuotaSnapshot, _parse_iso_utc
from .base import BaseQuotaProvider

CLAUDE_MIN_POLL_SECONDS = 60
CLAUDE_MANUAL_COOLDOWN_SECONDS = 12
CLAUDE_USER_AGENT = "AntigravityQuotaHUD/1.1 (+readonly)"


def load_claude_credentials(secrets_path: Optional[Path] = None) -> tuple[str, str]:
    """读取本机保存的 Claude 只读 sessionKey 与 organization_id"""
    path = secrets_path or get_provider_secrets_path()
    if not path.is_file():
        return "", ""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        claude = raw.get("claude") if isinstance(raw, dict) else None
        if not isinstance(claude, dict):
            return "", ""
        key = str(claude.get("session_key") or "").strip()
        org = str(claude.get("organization_id") or "").strip()
        return key, org
    except Exception:
        return "", ""


def save_claude_credentials(
    session_key: str,
    org_id: str = "",
    secrets_path: Optional[Path] = None,
) -> None:
    """保存 Claude 只读凭据到本机应用目录（POSIX 上自动限制为 0600 权限）"""
    path = secrets_path or get_provider_secrets_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    data: dict = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}

    data["claude"] = {
        "session_key": session_key.strip(),
        "organization_id": org_id.strip(),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def clear_claude_credentials(secrets_path: Optional[Path] = None) -> None:
    """清除本机保存的 Claude 只读凭据"""
    path = secrets_path or get_provider_secrets_path()
    if not path.is_file():
        return
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict) and "claude" in loaded:
            del loaded["claude"]
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(loaded, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
    except Exception:
        pass


def detect_local_claude_oauth(oauth_path: Optional[Path] = None) -> str:
    """只读探测本机 Claude Code OAuth Token（绝不修改任何官方文件）"""
    path = oauth_path or (Path.home() / ".claude" / ".credentials.json")
    if not path.is_file():
        return ""
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(raw, dict):
            return ""
        oauth = raw.get("claudeAiOauth")
        if isinstance(oauth, dict):
            return str(oauth.get("accessToken") or "").strip()
    except Exception:
        return ""
    return ""


def _http_get_json(url: str, headers: dict[str, str], timeout: int = 10) -> object:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw)


def parse_claude_usage_payload(
    payload: dict,
    delta_fn: Callable[[str, float], tuple[float, float]],
) -> tuple[list[QuotaGroup], dict[str, float]]:
    """解析 Claude 官方 usage 响应并严格保证 remaining + used == 100.0"""
    groups: list[QuotaGroup] = []
    values: dict[str, float] = {}

    def _make_bucket(b_id: str, title: str, win: str, obj: object) -> Optional[QuotaBucket]:
        if not isinstance(obj, dict):
            return None
        util = obj.get("utilization")
        if util is None:
            return None
        try:
            used_pct = round(max(0.0, min(100.0, float(util))), 1)
        except (TypeError, ValueError):
            return None
        rem_pct = round(max(0.0, 100.0 - used_pct), 1)
        reset_dt = _parse_iso_utc(str(obj.get("resets_at") or ""))
        d_last, d_sess = delta_fn(b_id, rem_pct)
        values[b_id] = rem_pct
        return QuotaBucket(
            id=b_id,
            name=title,
            window=win,
            remaining_pct=rem_pct,
            used_pct=used_pct,
            reset_time_utc=reset_dt,
            delta_last=d_last,
            delta_session=d_sess,
        )

    main_buckets: list[QuotaBucket] = []
    b5 = _make_bucket("claude-5h", "5 小时滚动限额", "5h", payload.get("five_hour"))
    if b5 is not None:
        main_buckets.append(b5)
    b7 = _make_bucket("claude-weekly", "每周总额度", "weekly", payload.get("seven_day"))
    if b7 is not None:
        main_buckets.append(b7)
    if main_buckets:
        groups.append(
            QuotaGroup(
                name="Claude Models",
                description="Models within this group: Claude Sonnet, Claude Opus, Claude Haiku",
                buckets=main_buckets,
            )
        )

    for key, grp_name, desc in (
        ("seven_day_sonnet", "Claude Sonnet Weekly", "Sonnet 每周专项额度"),
        ("seven_day_opus", "Claude Opus Weekly", "Opus 每周专项额度"),
    ):
        sub_b = _make_bucket(f"claude-{key}", "每周专项额度", "weekly", payload.get(key))
        if sub_b is not None:
            groups.append(QuotaGroup(name=grp_name, description=desc, buckets=[sub_b]))

    return groups, values


class ClaudeProvider(BaseQuotaProvider):
    """Claude 只读配额数据源（严格 ≥60s 节流 + 异常自动熔断）"""

    provider_id = "claude"
    display_name = "Claude"
    min_poll_seconds = CLAUDE_MIN_POLL_SECONDS

    def __init__(
        self,
        secrets_path: Optional[Path] = None,
        oauth_path: Optional[Path] = None,
    ) -> None:
        super().__init__()
        self._secrets_path = secrets_path
        self._oauth_path = oauth_path
        self._last_request_ts: float = 0.0
        self._backoff_until_ts: float = 0.0
        self._backoff_reason: str = ""

    def is_configured(self) -> bool:
        sk, _ = load_claude_credentials(self._secrets_path)
        if sk:
            return True
        return bool(detect_local_claude_oauth(self._oauth_path))

    def reset_backoff(self) -> None:
        self._backoff_until_ts = 0.0
        self._backoff_reason = ""
        self._last_request_ts = 0.0

    def clear_cached_state(self) -> None:
        """清除内存中的历史快照、增量基线与熔断状态"""
        self._last_good = None
        self._baseline.clear()
        self._previous.clear()
        self._consecutive_failures = 0
        self.reset_backoff()

    def build_unconfigured_snapshot(self, now: Optional[datetime] = None) -> QuotaSnapshot:
        """零阻塞构造未配置引导快照"""
        return QuotaSnapshot(
            ok=False,
            fetched_at=now or datetime.now(timezone.utc),
            error="尚未配置 Claude 只读凭据",
            platform_id=self.provider_id,
            provider_name=self.display_name,
            needs_config=True,
            hint="点击下方「只读凭据配置」填入 sessionKey（仅存本机，≥60 秒低频查询）",
        )

    def _safe_cached_copy(self, hint: str = "") -> Optional[QuotaSnapshot]:
        good = self._last_good
        if good is None:
            return None
        return QuotaSnapshot(
            ok=True,
            fetched_at=good.fetched_at,
            groups=good.groups,
            error=good.error,
            stale=good.stale,
            consecutive_failures=good.consecutive_failures,
            platform_id=self.provider_id,
            provider_name=self.display_name,
            is_estimated=False,
            needs_config=False,
            hint=hint or good.hint,
        )

    def fetch(self, force: bool = False) -> QuotaSnapshot:
        now = datetime.now(timezone.utc)
        now_mono = time.monotonic()

        session_key, org_id = load_claude_credentials(self._secrets_path)
        oauth_token = "" if session_key else detect_local_claude_oauth(self._oauth_path)
        if not session_key and not oauth_token:
            return self.build_unconfigured_snapshot(now)

        # 熔断退避期内不发起后台自动请求
        if not force and now_mono < self._backoff_until_ts:
            stale = self.build_stale_fallback(self._backoff_reason)
            if stale is not None:
                return stale
            return self._fail(now, self._backoff_reason, needs_config=("401" in self._backoff_reason or "403" in self._backoff_reason))

        # 严格 60s 自动轮询节流 & 12s 手动刷新防抖冷却
        if self._last_request_ts > 0.0:
            elapsed = now_mono - self._last_request_ts
            if not force and elapsed < CLAUDE_MIN_POLL_SECONDS:
                cached = self._safe_cached_copy()
                if cached is not None:
                    return cached
            if force and elapsed < CLAUDE_MANUAL_COOLDOWN_SECONDS:
                cached = self._safe_cached_copy(hint="刷新冷却中（防风控保护）")
                if cached is not None:
                    return cached
                return self._fail(now, "操作过于频繁，请 12 秒后再试")

        self._last_request_ts = now_mono
        try:
            if session_key:
                headers = {
                    "Cookie": f"sessionKey={session_key}",
                    "User-Agent": CLAUDE_USER_AGENT,
                    "Accept": "application/json",
                }
                if not org_id:
                    orgs = _http_get_json("https://claude.ai/api/organizations", headers)
                    if isinstance(orgs, list) and orgs:
                        first = orgs[0] if isinstance(orgs[0], dict) else {}
                        org_id = str(first.get("uuid") or "").strip()
                        if org_id:
                            save_claude_credentials(session_key, org_id, self._secrets_path)
                if not org_id:
                    return self._fail(now, "未能获取 Claude Organization ID，请检查凭据", needs_config=True)
                payload = _http_get_json(f"https://claude.ai/api/organizations/{org_id}/usage", headers)
            else:
                headers = {
                    "Authorization": f"Bearer {oauth_token}",
                    "anthropic-beta": "oauth-2025-04-20",
                    "User-Agent": CLAUDE_USER_AGENT,
                    "Accept": "application/json",
                }
                payload = _http_get_json("https://api.anthropic.com/api/oauth/usage", headers)
        except urllib.error.HTTPError as exc:
            code = int(getattr(exc, "code", 0) or 0)
            if code in (401, 403):
                self._backoff_until_ts = time.monotonic() + 600.0
                self._backoff_reason = f"Claude 凭据失效或受限 (HTTP {code})，请更新只读凭据"
                return self._fail(now, self._backoff_reason, needs_config=True)
            if code == 429:
                retry_hdr = ""
                try:
                    retry_hdr = str(exc.headers.get("Retry-After") or "")
                except Exception:
                    retry_hdr = ""
                retry_sec = int(retry_hdr) if retry_hdr.isdigit() else 300
                retry_sec = max(120, min(1800, retry_sec))
                self._backoff_until_ts = time.monotonic() + float(retry_sec)
                self._backoff_reason = f"触发 Claude 频控保护 (429)，已暂停自动同步 {retry_sec}s"
                return self._fail(now, self._backoff_reason)
            return self._fail(now, f"Claude 接口异常 (HTTP {code})")
        except TimeoutError:
            return self._fail(now, "Claude 请求超时，请检查网络或代理设置")
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), TimeoutError):
                return self._fail(now, "Claude 请求超时，请检查网络或代理设置")
            return self._fail(now, "无法连接 Claude 服务，请检查网络或代理")
        except Exception as exc:
            return self._fail(now, f"Claude 请求失败: {type(exc).__name__}")

        if not isinstance(payload, dict):
            return self._fail(now, "Claude 返回数据格式异常")

        groups, values = parse_claude_usage_payload(payload, self._compute_deltas)
        if not groups:
            return self._fail(now, "未解析到 Claude 配额窗口数据")

        self._backoff_until_ts = 0.0
        self._backoff_reason = ""
        snap = QuotaSnapshot(
            ok=True,
            fetched_at=now,
            groups=groups,
            stale=False,
            consecutive_failures=0,
            platform_id=self.provider_id,
            provider_name=self.display_name,
            is_estimated=False,
            needs_config=False,
            hint="只读低频同步 (≥60s)",
        )
        return self._commit_success_values(values, snap)
