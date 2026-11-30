"""ChatGPT 混合估算配额数据源（限流响应状态 + 本地滑动时间窗口计数 + 手动校准）"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from ..config import get_chatgpt_state_path
from ..quota_service import QuotaBucket, QuotaGroup, QuotaSnapshot
from .base import BaseQuotaProvider

CHATGPT_PLANS: dict[str, dict[str, object]] = {
    "plus": {
        "label": "ChatGPT Plus",
        "short_window_hours": 3,
        "short_limit": 80,
        "weekly_limit": 400,
    },
    "team": {
        "label": "ChatGPT Team",
        "short_window_hours": 3,
        "short_limit": 160,
        "weekly_limit": 800,
    },
    "pro": {
        "label": "ChatGPT Pro",
        "short_window_hours": 5,
        "short_limit": 300,
        "weekly_limit": 2000,
    },
    "custom": {
        "label": "自定义",
        "short_window_hours": 5,
        "short_limit": 100,
        "weekly_limit": 500,
    },
}


@dataclass
class ChatGPTState:
    plan: str = "plus"
    short_window_hours: int = 3
    short_limit: int = 80
    weekly_limit: int = 400
    events: list[float] = field(default_factory=list)
    rate_limited_until: Optional[float] = None

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "ChatGPTState":
        p = path or get_chatgpt_state_path()
        if not p.is_file():
            st = cls()
            st.save(p)
            return st
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return cls()
            plan = str(raw.get("plan") or "plus").strip().lower()
            if plan not in CHATGPT_PLANS:
                plan = "plus"
            short_h = max(1, min(24, int(raw.get("short_window_hours") or CHATGPT_PLANS[plan]["short_window_hours"])))
            short_l = max(1, min(5000, int(raw.get("short_limit") or CHATGPT_PLANS[plan]["short_limit"])))
            week_l = max(1, min(20000, int(raw.get("weekly_limit") or CHATGPT_PLANS[plan]["weekly_limit"])))
            events = [float(x) for x in (raw.get("events") or []) if isinstance(x, (int, float))]
            rl = raw.get("rate_limited_until")
            rl_f = float(rl) if isinstance(rl, (int, float)) else None
            return cls(
                plan=plan,
                short_window_hours=short_h,
                short_limit=short_l,
                weekly_limit=week_l,
                events=events,
                rate_limited_until=rl_f,
            )
        except Exception:
            return cls()

    def save(self, path: Optional[Path] = None) -> None:
        p = path or get_chatgpt_state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)


class ChatGPTProvider(BaseQuotaProvider):
    """ChatGPT 混合配额数据源（本地时间窗口自动淘汰 + 限流冷却 + 手动校准）"""

    provider_id = "chatgpt"
    display_name = "ChatGPT"
    min_poll_seconds = 30

    def __init__(self, state_path: Optional[Path] = None) -> None:
        super().__init__()
        self._state_path = state_path
        self._state = ChatGPTState.load(self._state_path)

    @property
    def state(self) -> ChatGPTState:
        return self._state

    def _prune_and_save(self, now_ts: float) -> None:
        week_cutoff = now_ts - 7 * 86400.0
        before_len = len(self._state.events)
        self._state.events = sorted(ts for ts in self._state.events if week_cutoff <= ts <= now_ts + 60.0)
        changed = len(self._state.events) != before_len
        if self._state.rate_limited_until is not None and self._state.rate_limited_until <= now_ts:
            self._state.rate_limited_until = None
            changed = True
        if changed:
            self._state.save(self._state_path)

    def _build_snapshot(self, now: Optional[datetime] = None) -> QuotaSnapshot:
        now_utc = now or datetime.now(timezone.utc)
        now_ts = now_utc.timestamp()
        self._prune_and_save(now_ts)

        st = self._state
        short_sec = st.short_window_hours * 3600.0
        short_cutoff = now_ts - short_sec
        short_events = [ts for ts in st.events if ts >= short_cutoff]
        short_used = len(short_events)
        week_used = len(st.events)

        is_rate_limited = st.rate_limited_until is not None and st.rate_limited_until > now_ts
        if is_rate_limited:
            short_used_pct = 100.0
            short_rem_pct = 0.0
            short_reset_dt = datetime.fromtimestamp(float(st.rate_limited_until), tz=timezone.utc)
        else:
            short_used_pct = round(min(100.0, (short_used / max(1, st.short_limit)) * 100.0), 1)
            short_rem_pct = round(max(0.0, 100.0 - short_used_pct), 1)
            if short_events:
                short_reset_dt = datetime.fromtimestamp(short_events[0] + short_sec, tz=timezone.utc)
            else:
                short_reset_dt = None

        week_used_pct = round(min(100.0, (week_used / max(1, st.weekly_limit)) * 100.0), 1)
        week_rem_pct = round(max(0.0, 100.0 - week_used_pct), 1)
        week_reset_dt = (
            datetime.fromtimestamp(st.events[0] + 7 * 86400.0, tz=timezone.utc)
            if st.events
            else None
        )

        d5_last, d5_sess = self._compute_deltas("chatgpt-5h", short_rem_pct)
        dw_last, dw_sess = self._compute_deltas("chatgpt-weekly", week_rem_pct)

        plan_label = str(CHATGPT_PLANS.get(st.plan, CHATGPT_PLANS["custom"])["label"])
        short_name = f"{st.short_window_hours} 小时滚动估算 ({short_used}/{st.short_limit})"
        if is_rate_limited:
            short_name = f"{st.short_window_hours} 小时窗口（已触发限流）"

        b_short = QuotaBucket(
            id="chatgpt-5h",
            name=short_name,
            window="5h",
            remaining_pct=short_rem_pct,
            used_pct=short_used_pct,
            reset_time_utc=short_reset_dt,
            delta_last=d5_last,
            delta_session=d5_sess,
        )
        b_week = QuotaBucket(
            id="chatgpt-weekly",
            name=f"每周对话估算 ({week_used}/{st.weekly_limit})",
            window="weekly",
            remaining_pct=week_rem_pct,
            used_pct=week_used_pct,
            reset_time_utc=week_reset_dt,
            delta_last=dw_last,
            delta_session=dw_sess,
        )

        group = QuotaGroup(
            name=f"{plan_label}（混合估算）",
            description="混合模式：本地滑动窗口统计 + 限流冷却倒计时（可随时手动校准）",
            buckets=[b_short, b_week],
        )
        snap = QuotaSnapshot(
            ok=True,
            fetched_at=now_utc,
            groups=[group],
            stale=False,
            consecutive_failures=0,
            platform_id=self.provider_id,
            provider_name=self.display_name,
            is_estimated=True,
            needs_config=False,
            hint="估算模型 · 支持 +1 计数/标记限流/手动校准",
        )
        return self._commit_success_values(
            {"chatgpt-5h": short_rem_pct, "chatgpt-weekly": week_rem_pct},
            snap,
        )

    def fetch(self, force: bool = False, now: Optional[datetime] = None) -> QuotaSnapshot:
        return self._build_snapshot(now=now)

    def record_message(self, count: int = 1, now: Optional[datetime] = None) -> QuotaSnapshot:
        now_utc = now or datetime.now(timezone.utc)
        now_ts = now_utc.timestamp()
        for i in range(max(1, int(count))):
            self._state.events.append(now_ts - i * 0.01)
        self._state.save(self._state_path)
        return self._build_snapshot(now=now_utc)

    def mark_rate_limited(self, reset_in_minutes: int = 180, now: Optional[datetime] = None) -> QuotaSnapshot:
        now_utc = now or datetime.now(timezone.utc)
        mins = max(1, min(7 * 1440, int(reset_in_minutes)))
        self._state.rate_limited_until = (now_utc + timedelta(minutes=mins)).timestamp()
        self._state.save(self._state_path)
        return self._build_snapshot(now=now_utc)

    def clear_rate_limit(self, now: Optional[datetime] = None) -> QuotaSnapshot:
        self._state.rate_limited_until = None
        self._state.save(self._state_path)
        return self._build_snapshot(now=now)

    def reset_window(self, now: Optional[datetime] = None) -> QuotaSnapshot:
        self._state.events = []
        self._state.rate_limited_until = None
        self._state.save(self._state_path)
        return self._build_snapshot(now=now)

    def calibrate(
        self,
        plan: str = "plus",
        short_window_hours: Optional[int] = None,
        short_limit: Optional[int] = None,
        weekly_limit: Optional[int] = None,
        short_remaining_pct: Optional[float] = None,
        weekly_remaining_pct: Optional[float] = None,
        reset_in_minutes: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> QuotaSnapshot:
        """按剩余百分比与重置倒计时校准本地滑动窗口事件池"""
        now_utc = now or datetime.now(timezone.utc)
        now_ts = now_utc.timestamp()

        plan_key = plan.strip().lower()
        if plan_key not in CHATGPT_PLANS:
            plan_key = "custom"
        preset = CHATGPT_PLANS[plan_key]
        self._state.plan = plan_key
        self._state.short_window_hours = max(
            1, min(24, int(short_window_hours or preset["short_window_hours"]))
        )
        self._state.short_limit = max(1, min(5000, int(short_limit or preset["short_limit"])))
        self._state.weekly_limit = max(1, min(20000, int(weekly_limit or preset["weekly_limit"])))

        if short_remaining_pct is not None or weekly_remaining_pct is not None:
            short_sec = self._state.short_window_hours * 3600.0
            cur_short_count = len([ts for ts in self._state.events if ts >= now_ts - short_sec])
            cur_week_count = len([ts for ts in self._state.events if ts >= now_ts - 7 * 86400.0])

            target_short = (
                int(round(self._state.short_limit * (100.0 - max(0.0, min(100.0, float(short_remaining_pct)))) / 100.0))
                if short_remaining_pct is not None
                else cur_short_count
            )
            target_week = (
                int(round(self._state.weekly_limit * (100.0 - max(0.0, min(100.0, float(weekly_remaining_pct)))) / 100.0))
                if weekly_remaining_pct is not None
                else max(cur_week_count, target_short)
            )
            target_week = max(target_week, target_short)

            new_events: list[float] = []
            if target_short > 0:
                if reset_in_minutes is not None and reset_in_minutes > 0:
                    oldest_short_ts = now_ts - short_sec + min(short_sec - 30.0, float(reset_in_minutes) * 60.0)
                else:
                    oldest_short_ts = now_ts - 60.0
                new_events.append(oldest_short_ts)
                for idx in range(1, target_short):
                    new_events.append(now_ts - min(30.0, idx * 0.01))

            extra_week = max(0, target_week - target_short)
            older_ts = max(now_ts - 6.5 * 86400.0, now_ts - short_sec - 3600.0)
            for idx in range(extra_week):
                new_events.append(older_ts - idx * 0.01)

            self._state.events = new_events
            if short_remaining_pct is not None and float(short_remaining_pct) > 0.0:
                self._state.rate_limited_until = None

        if reset_in_minutes is not None and short_remaining_pct is not None and float(short_remaining_pct) <= 0.0:
            self._state.rate_limited_until = (now_utc + timedelta(minutes=max(1, int(reset_in_minutes)))).timestamp()

        self._state.save(self._state_path)
        return self._build_snapshot(now=now_utc)
