"""Antigravity 配额数据源插件（复用既有零消耗 QuotaTracker）"""
from __future__ import annotations

from typing import Optional

from ..quota_service import QuotaSnapshot, QuotaTracker
from .base import BaseQuotaProvider


class AntigravityProvider(BaseQuotaProvider):
    provider_id = "antigravity"
    display_name = "Antigravity"
    min_poll_seconds = 30

    def __init__(self, tracker: Optional[QuotaTracker] = None) -> None:
        super().__init__()
        self._tracker = tracker or QuotaTracker()

    @property
    def last_good(self) -> Optional[QuotaSnapshot]:
        return self._tracker.last_good

    @property
    def consecutive_failures(self) -> int:
        return self._tracker.consecutive_failures

    def fetch(self, force: bool = False) -> QuotaSnapshot:
        snap = self._tracker.fetch()
        snap.platform_id = self.provider_id
        snap.provider_name = self.display_name
        return snap

    def build_stale_fallback(self, error: str) -> Optional[QuotaSnapshot]:
        stale = self._tracker.build_stale_fallback(error)
        if stale is not None:
            stale.platform_id = self.provider_id
            stale.provider_name = self.display_name
        return stale
