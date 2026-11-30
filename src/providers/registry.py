"""多平台配额 Provider 注册表与统一调度节流器"""
from __future__ import annotations

import time
from typing import Optional

from ..quota_service import QuotaSnapshot
from .antigravity import AntigravityProvider
from .base import BaseQuotaProvider
from .chatgpt import ChatGPTProvider
from .claude import ClaudeProvider


class ProviderRegistry:
    """管理所有已注册 AI 平台的 Provider、缓存快照与最小安全轮询节流"""

    def __init__(self, providers: Optional[list[BaseQuotaProvider]] = None) -> None:
        items = providers or [
            AntigravityProvider(),
            ClaudeProvider(),
            ChatGPTProvider(),
        ]
        self._providers: dict[str, BaseQuotaProvider] = {p.provider_id: p for p in items}
        self._snapshots: dict[str, QuotaSnapshot] = {}
        self._last_fetch_ts: dict[str, float] = {}

    @property
    def platform_ids(self) -> list[str]:
        return list(self._providers.keys())

    def get(self, platform_id: str) -> BaseQuotaProvider:
        pid = (platform_id or "antigravity").strip().lower()
        return self._providers.get(pid) or self._providers["antigravity"]

    def can_auto_fetch(
        self,
        platform_id: str,
        global_refresh_seconds: int,
        now_ts: Optional[float] = None,
    ) -> bool:
        provider = self.get(platform_id)
        now = time.monotonic() if now_ts is None else now_ts
        last = self._last_fetch_ts.get(provider.provider_id)
        if last is None:
            return True
        effective_interval = max(int(global_refresh_seconds), int(provider.min_poll_seconds))
        return (now - last) >= effective_interval

    def mark_fetched(self, platform_id: str, now_ts: Optional[float] = None) -> None:
        pid = self.get(platform_id).provider_id
        self._last_fetch_ts[pid] = time.monotonic() if now_ts is None else now_ts

    def get_snapshot(self, platform_id: str) -> Optional[QuotaSnapshot]:
        pid = self.get(platform_id).provider_id
        return self._snapshots.get(pid)

    def set_snapshot(self, platform_id: str, snap: QuotaSnapshot) -> None:
        pid = self.get(platform_id).provider_id
        self._snapshots[pid] = snap

    def all_snapshots(self) -> dict[str, QuotaSnapshot]:
        return dict(self._snapshots)
