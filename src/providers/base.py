"""多平台 AI 配额数据源抽象基类"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional

from ..quota_service import QuotaSnapshot


class BaseQuotaProvider(ABC):
    """所有 AI 平台算力数据源插件的统一接口"""

    provider_id: str = ""
    display_name: str = ""
    min_poll_seconds: int = 30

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

    def is_configured(self) -> bool:
        return True

    def _compute_deltas(self, bucket_id: str, rem_pct: float) -> tuple[float, float]:
        if bucket_id not in self._baseline:
            self._baseline[bucket_id] = rem_pct
        prev_val = self._previous.get(bucket_id, rem_pct)
        delta_last = round(rem_pct - prev_val, 1)
        delta_session = round(rem_pct - self._baseline[bucket_id], 1)
        return delta_last, delta_session

    def _commit_success_values(self, values: dict[str, float], snap: QuotaSnapshot) -> QuotaSnapshot:
        self._previous.update(values)
        self._consecutive_failures = 0
        self._last_good = snap
        return snap

    def _fail(
        self,
        now: datetime,
        error: str,
        needs_config: bool = False,
        hint: str = "",
    ) -> QuotaSnapshot:
        self._consecutive_failures += 1
        return QuotaSnapshot(
            ok=False,
            fetched_at=now,
            error=error,
            stale=False,
            consecutive_failures=self._consecutive_failures,
            platform_id=self.provider_id,
            provider_name=self.display_name,
            needs_config=needs_config,
            hint=hint,
        )

    def build_stale_fallback(self, error: str) -> Optional[QuotaSnapshot]:
        """存在历史有效数据时构造保鲜降级快照（不清空血条、不闪红惊扰）"""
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
            platform_id=self.provider_id,
            provider_name=self.display_name,
            is_estimated=good.is_estimated,
            needs_config=False,
            hint=good.hint,
        )

    @abstractmethod
    def fetch(self, force: bool = False) -> QuotaSnapshot:
        """采集并返回统一 QuotaSnapshot"""
