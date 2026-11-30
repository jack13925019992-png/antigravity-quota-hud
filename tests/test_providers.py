"""多平台 Provider 插件层（Claude 只读防风控 + ChatGPT 混合估算 + Registry 节流）单元测试"""
from __future__ import annotations

import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from src.providers import (
    CLAUDE_MIN_POLL_SECONDS,
    AntigravityProvider,
    ChatGPTProvider,
    ClaudeProvider,
    ProviderRegistry,
    save_claude_credentials,
)


SAMPLE_CLAUDE_USAGE = {
    "five_hour": {"utilization": 22.4, "resets_at": "2026-11-30T19:00:00Z"},
    "seven_day": {"utilization": 41.0, "resets_at": "2026-12-05T00:00:00Z"},
    "seven_day_sonnet": {"utilization": 15.5, "resets_at": "2026-12-05T00:00:00Z"},
}


class ProvidersTest(unittest.TestCase):
    def test_claude_unconfigured_and_rate_limit_protection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sec_path = Path(td) / "secrets.json"
            oauth_path = Path(td) / "missing_oauth.json"
            prov = ClaudeProvider(secrets_path=sec_path, oauth_path=oauth_path)

            # 未配置时给出友好只读提示，不发起网络请求
            with patch("src.providers.claude._http_get_json") as mock_http:
                snap0 = prov.fetch(force=False)
                self.assertFalse(snap0.ok)
                self.assertTrue(snap0.needs_config)
                mock_http.assert_not_called()

            # 配置只读 sessionKey 后解析 five_hour / seven_day / seven_day_sonnet
            save_claude_credentials("sk-ant-sid01-test", "org-uuid-123", secrets_path=sec_path)
            with patch("src.providers.claude._http_get_json", return_value=SAMPLE_CLAUDE_USAGE) as mock_http:
                snap1 = prov.fetch(force=False)
                self.assertTrue(snap1.ok)
                self.assertEqual(snap1.platform_id, "claude")
                self.assertEqual(mock_http.call_count, 1)

                grp = snap1.find_primary_group("claude")
                b5 = grp.get_bucket("5h")
                bw = grp.get_bucket("weekly")
                self.assertEqual(b5.remaining_pct, 77.6)
                self.assertEqual(b5.used_pct, 22.4)
                self.assertEqual(bw.remaining_pct, 59.0)
                self.assertEqual(round(b5.remaining_pct + b5.used_pct, 1), 100.0)

                # 60 秒内再次后台自动刷新必须命中缓存，禁止重复打接口
                snap_cached = prov.fetch(force=False)
                self.assertTrue(snap_cached.ok)
                self.assertEqual(mock_http.call_count, 1)

            # 遇 429 触发熔断保护，退避期内后台请求不打接口
            prov.reset_backoff()
            err429 = urllib.error.HTTPError(
                url="https://claude.ai/api/organizations/org-uuid-123/usage",
                code=429,
                msg="Too Many Requests",
                hdrs={"Retry-After": "180"},
                fp=None,
            )
            with patch("src.providers.claude._http_get_json", side_effect=err429) as mock_http_err:
                snap_err = prov.fetch(force=True)
                self.assertFalse(snap_err.ok)
                self.assertEqual(mock_http_err.call_count, 1)
                # 退避期内后台自动刷新走保鲜降级，不发新请求
                snap_bk = prov.fetch(force=False)
                self.assertTrue(snap_bk.ok)
                self.assertTrue(snap_bk.stale)
                self.assertEqual(mock_http_err.call_count, 1)

    def test_chatgpt_hybrid_sliding_window_rate_limit_and_calibrate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st_path = Path(td) / "chatgpt_state.json"
            prov = ChatGPTProvider(state_path=st_path)
            t0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)

            # 初始满额
            s0 = prov.fetch(now=t0)
            self.assertTrue(s0.ok)
            self.assertTrue(s0.is_estimated)
            b5 = s0.groups[0].get_bucket("5h")
            self.assertEqual(b5.remaining_pct, 100.0)

            # 记录 8 次对话（Plus 默认 3h/80 次 -> 已用 10%，剩余 90%）
            for i in range(8):
                s_rec = prov.record_message(1, now=t0 + timedelta(minutes=i))
            b5_after = s_rec.groups[0].get_bucket("5h")
            self.assertEqual(b5_after.used_pct, 10.0)
            self.assertEqual(b5_after.remaining_pct, 90.0)
            self.assertEqual(round(b5_after.used_pct + b5_after.remaining_pct, 1), 100.0)

            # 3 小时 15 分钟后这 8 条记录滑出短窗恢复 100%，但仍计入 7 天周额度（400 次中的 8 次 = 2%）
            t_later = t0 + timedelta(hours=3, minutes=15)
            s_later = prov.fetch(now=t_later)
            self.assertEqual(s_later.groups[0].get_bucket("5h").remaining_pct, 100.0)
            self.assertEqual(s_later.groups[0].get_bucket("weekly").remaining_pct, 98.0)

            # 标记限流 60 分钟 -> 短窗直接置 0%，倒计时 60 分钟后自动恢复
            s_lim = prov.mark_rate_limited(60, now=t_later)
            self.assertEqual(s_lim.groups[0].get_bucket("5h").remaining_pct, 0.0)
            self.assertEqual(s_lim.groups[0].get_bucket("5h").remaining_seconds(t_later), 3600)

            s_recov = prov.fetch(now=t_later + timedelta(minutes=61))
            self.assertEqual(s_recov.groups[0].get_bucket("5h").remaining_pct, 100.0)

            # 手动校准到 Pro 套餐 50% 剩余与重启持久化验证
            s_cal = prov.calibrate(
                plan="pro",
                short_remaining_pct=50.0,
                weekly_remaining_pct=80.0,
                reset_in_minutes=120,
                now=t_later,
            )
            self.assertEqual(s_cal.groups[0].get_bucket("5h").remaining_pct, 50.0)
            self.assertEqual(s_cal.groups[0].get_bucket("weekly").remaining_pct, 80.0)

            prov_reload = ChatGPTProvider(state_path=st_path)
            s_reload = prov_reload.fetch(now=t_later)
            self.assertEqual(s_reload.groups[0].get_bucket("5h").remaining_pct, 50.0)

    def test_provider_registry_throttling(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg = ProviderRegistry(
                providers=[
                    AntigravityProvider(),
                    ClaudeProvider(secrets_path=Path(td) / "s.json", oauth_path=Path(td) / "o.json"),
                    ChatGPTProvider(state_path=Path(td) / "g.json"),
                ]
            )
            self.assertTrue(reg.can_auto_fetch("claude", global_refresh_seconds=30, now_ts=100.0))
            reg.mark_fetched("claude", now_ts=100.0)
            # 即使全局设了 30 秒，Claude 仍然强制至少间隔 60 秒
            self.assertEqual(CLAUDE_MIN_POLL_SECONDS, 60)
            self.assertFalse(reg.can_auto_fetch("claude", global_refresh_seconds=30, now_ts=145.0))
            self.assertTrue(reg.can_auto_fetch("claude", global_refresh_seconds=30, now_ts=161.0))


if __name__ == "__main__":
    unittest.main()
