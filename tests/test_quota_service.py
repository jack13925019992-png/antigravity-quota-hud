"""quota_service 单元测试"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from src.quota_service import QuotaTracker


SAMPLE_JSON_1 = {
    "conversation_id": "",
    "status": "SUCCESS",
    "num_turns": 0,
    "usage": {"total_tokens": 0},
    "command": {
        "name": "usage",
        "data": {
            "groups": [
                {
                    "name": "Gemini Models",
                    "description": "Models within this group: Gemini 4 Neon, Gemini 4 Carbon",
                    "buckets": [
                        {
                            "id": "gemini-weekly",
                            "name": "Weekly Limit Remaining",
                            "window": "weekly",
                            "remaining_fraction": 0.935097754,
                            "reset_time": "2026-12-04T14:19:42Z",
                        },
                        {
                            "id": "gemini-5h",
                            "name": "Five Hour Limit Remaining",
                            "window": "5h",
                            "remaining_fraction": 0.81179744,
                            "reset_time": "2026-11-27T19:19:42Z",
                        },
                    ],
                },
                {
                    "name": "Claude and GPT models",
                    "description": "Models within this group: Claude Opus 5.5",
                    "buckets": [
                        {
                            "id": "3p-5h",
                            "name": "Five Hour Limit Remaining",
                            "window": "5h",
                            "remaining_fraction": 1.0,
                            "reset_time": "1970-01-01T00:00:00Z",
                        }
                    ],
                },
            ]
        },
    },
}

SAMPLE_JSON_2 = {
    "status": "SUCCESS",
    "command": {
        "name": "usage",
        "data": {
            "groups": [
                {
                    "name": "Gemini Models",
                    "description": "",
                    "buckets": [
                        {
                            "id": "gemini-5h",
                            "name": "Five Hour Limit Remaining",
                            "window": "5h",
                            "remaining_fraction": 0.805,
                            "reset_time": "2026-11-27T19:19:42Z",
                        }
                    ],
                }
            ]
        },
    },
}


class FakeProc:
    def __init__(self, payload: dict) -> None:
        self.returncode = 0
        self.stdout = json.dumps(payload)
        self.stderr = ""


class QuotaServiceTest(unittest.TestCase):
    @patch("src.quota_service.find_agy_binary", return_value="agy")
    @patch("src.quota_service.subprocess.run")
    def test_precision_all_groups_and_deltas(self, mock_run, _mock_bin) -> None:
        mock_run.side_effect = [FakeProc(SAMPLE_JSON_1), FakeProc(SAMPLE_JSON_2)]
        tracker = QuotaTracker()

        snap1 = tracker.fetch()
        self.assertTrue(snap1.ok)
        self.assertEqual(len(snap1.groups), 2)

        gemini = snap1.find_primary_group("gemini")
        self.assertIsNotNone(gemini)
        # 5h 应排在 weekly 之前
        self.assertEqual(gemini.buckets[0].window, "5h")
        self.assertEqual(gemini.buckets[1].window, "weekly")
        # 保留 0.1% 精度
        self.assertEqual(gemini.buckets[0].remaining_pct, 81.2)
        self.assertEqual(gemini.buckets[0].used_pct, 18.8)
        self.assertEqual(gemini.buckets[1].remaining_pct, 93.5)
        self.assertEqual(gemini.buckets[0].delta_session, 0.0)

        # 第二次采样模拟消耗了 0.7%
        snap2 = tracker.fetch()
        self.assertTrue(snap2.ok)
        b5_2 = snap2.find_primary_group("gemini").get_bucket("5h")
        self.assertEqual(b5_2.remaining_pct, 80.5)
        self.assertEqual(b5_2.used_pct, 19.5)
        self.assertEqual(b5_2.delta_last, -0.7)
        self.assertEqual(b5_2.delta_session, -0.7)

        # 验证倒计时格式
        ref_now = datetime(2026, 11, 27, 15, 19, 42, tzinfo=timezone.utc)
        self.assertEqual(b5_2.format_countdown_short(ref_now), "4h00m")
        self.assertEqual(snap1.find_primary_group("claude").keyword, "claude")

    @patch("src.quota_service.find_agy_binary", return_value="agy")
    @patch("src.quota_service.subprocess.run")
    def test_stale_while_revalidate_fallback(self, mock_run, _mock_bin) -> None:
        class ErrProc:
            returncode = 1
            stdout = ""
            stderr = 'error: Eligibility check failed: Get "https://www.googleapis.com/oauth2/v2/userinfo": EOF'

        mock_run.side_effect = [FakeProc(SAMPLE_JSON_1), ErrProc(), FakeProc(SAMPLE_JSON_2)]
        tracker = QuotaTracker()

        snap_ok = tracker.fetch()
        self.assertTrue(snap_ok.ok)
        self.assertFalse(snap_ok.stale)
        self.assertEqual(tracker.consecutive_failures, 0)

        # 瞬时网络抖动：返回失败计数递增，同时可构造完整保鲜快照不清空血条
        snap_err = tracker.fetch()
        self.assertFalse(snap_err.ok)
        self.assertEqual(snap_err.consecutive_failures, 1)
        self.assertEqual(tracker.consecutive_failures, 1)

        stale = tracker.build_stale_fallback(snap_err.error)
        self.assertIsNotNone(stale)
        self.assertTrue(stale.ok)
        self.assertTrue(stale.stale)
        self.assertEqual(stale.consecutive_failures, 1)
        self.assertEqual(len(stale.groups), 2)

        # 恢复成功后连续失败计数归零
        snap_rec = tracker.fetch()
        self.assertTrue(snap_rec.ok)
        self.assertFalse(snap_rec.stale)
        self.assertEqual(tracker.consecutive_failures, 0)

    def test_non_interactive_env_and_browser_error_handling(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td)
            captured: dict = {}

            def fake_run(cmd, **kwargs):
                captured["cmd"] = cmd
                captured["kwargs"] = kwargs
                return FakeProc(SAMPLE_JSON_1)

            with (
                patch("src.quota_service.get_app_data_dir", return_value=app_dir),
                patch("src.quota_service.find_agy_binary", return_value="agy"),
                patch("src.quota_service.subprocess.run", side_effect=fake_run),
            ):
                tracker = QuotaTracker()
                snap = tracker.fetch()
                self.assertTrue(snap.ok)

            kwargs = captured["kwargs"]
            cmd = captured["cmd"]
            self.assertIn("--print-timeout", cmd)
            self.assertIn("18s", cmd)
            self.assertEqual(kwargs.get("stdin"), subprocess.DEVNULL)
            env = kwargs.get("env") or {}
            self.assertEqual(env.get("AGY_CLI_DISABLE_AUTO_UPDATE"), "true")
            self.assertEqual(env.get("NO_BROWSER"), "1")
            self.assertTrue(bool(env.get("BROWSER")))
            self.assertEqual(env.get("CI"), "1")
            if sys.platform != "win32":
                shim_dir = app_dir / "no_browser_bin"
                first_path = (env.get("PATH") or "").split(os.pathsep)[0]
                self.assertEqual(first_path, str(shim_dir))
                open_shim = shim_dir / "open"
                self.assertTrue(open_shim.is_file())
                self.assertTrue(os.access(open_shim, os.X_OK))

            class BrowserErrProc:
                returncode = 1
                stdout = ""
                stderr = "Failed to open browser: https://accounts.google.com/o/oauth2/auth?redirect_uri=https://antigravity.google/oauth-callback"

            with (
                patch("src.quota_service.get_app_data_dir", return_value=app_dir),
                patch("src.quota_service.find_agy_binary", return_value="agy"),
                patch(
                    "src.quota_service.subprocess.run",
                    side_effect=[
                        BrowserErrProc(),
                        subprocess.TimeoutExpired(cmd="agy", timeout=25),
                    ],
                ),
            ):
                err1 = tracker.fetch()
                self.assertFalse(err1.ok)
                self.assertIn("已阻止弹出浏览器", err1.error)
                stale1 = tracker.build_stale_fallback(err1.error)
                self.assertIsNotNone(stale1)
                self.assertTrue(stale1.ok and stale1.stale)

                err2 = tracker.fetch()
                self.assertFalse(err2.ok)
                self.assertIn("查询超时", err2.error)
                stale2 = tracker.build_stale_fallback(err2.error)
                self.assertIsNotNone(stale2)
                self.assertTrue(stale2.ok and stale2.stale)


if __name__ == "__main__":
    unittest.main()
