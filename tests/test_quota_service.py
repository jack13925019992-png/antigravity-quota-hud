"""quota_service 单元测试"""
import json
import unittest
from datetime import datetime, timezone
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


if __name__ == "__main__":
    unittest.main()
