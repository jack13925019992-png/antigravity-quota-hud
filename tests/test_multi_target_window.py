"""双端多目标窗口识别、Brave 标题匹配、三态跟随逻辑与配置迁移单元测试"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.config import (
    FOLLOW_ALL_AI,
    FOLLOW_ALWAYS,
    FOLLOW_ANTIGRAVITY_ONLY,
    HudConfig,
)
from src.window_dock import (
    TargetWindowInfo,
    classify_target_window,
    match_brave_title,
    select_macos_target_window,
    should_show_hud_for_window,
)


class MultiTargetWindowTest(unittest.TestCase):
    def test_classify_windows_and_macos_targets(self) -> None:
        # Windows 端五类目标识别
        self.assertEqual(
            classify_target_window("Antigravity.exe", "workspace - Antigravity", FOLLOW_ALL_AI, "win32"),
            ("antigravity", "desktop"),
        )
        self.assertEqual(
            classify_target_window("brave.exe", "Claude - Brave", FOLLOW_ALL_AI, "win32"),
            ("claude", "brave"),
        )
        self.assertEqual(
            classify_target_window("brave.exe", "ChatGPT - Brave", FOLLOW_ALL_AI, "win32"),
            ("chatgpt", "brave"),
        )
        self.assertIsNone(
            classify_target_window("brave.exe", "GitHub - Brave", FOLLOW_ALL_AI, "win32")
        )
        self.assertEqual(
            classify_target_window("Claude.exe", "Claude", FOLLOW_ALL_AI, "win32"),
            ("claude", "desktop"),
        )
        self.assertEqual(
            classify_target_window("ChatGPT.exe", "ChatGPT", FOLLOW_ALL_AI, "win32"),
            ("chatgpt", "desktop"),
        )

        # macOS 端五类目标识别（含 bundle_id 兜底）
        self.assertEqual(
            classify_target_window("Antigravity", "main.py", FOLLOW_ALL_AI, "darwin"),
            ("antigravity", "desktop"),
        )
        self.assertEqual(
            classify_target_window("Brave Browser", "New Chat - Claude", FOLLOW_ALL_AI, "darwin"),
            ("claude", "brave"),
        )
        self.assertEqual(
            classify_target_window(
                "Brave Browser Beta",
                "ChatGPT",
                FOLLOW_ALL_AI,
                "darwin",
                bundle_id="com.brave.Browser.beta",
            ),
            ("chatgpt", "brave"),
        )
        self.assertIsNone(
            classify_target_window("Brave Browser", "YouTube - Brave", FOLLOW_ALL_AI, "darwin")
        )
        self.assertEqual(
            classify_target_window(
                "Claude", "", FOLLOW_ALL_AI, "darwin", bundle_id="com.anthropic.claudefordesktop"
            ),
            ("claude", "desktop"),
        )
        self.assertEqual(
            classify_target_window(
                "ChatGPT", "", FOLLOW_ALL_AI, "darwin", bundle_id="com.openai.chat"
            ),
            ("chatgpt", "desktop"),
        )

        # 仅随反重力模式屏蔽非反重力窗口
        self.assertIsNone(
            classify_target_window("brave.exe", "Claude - Brave", FOLLOW_ANTIGRAVITY_ONLY, "win32")
        )
        self.assertEqual(
            classify_target_window("antigravity.exe", "IDE", FOLLOW_ANTIGRAVITY_ONLY, "win32"),
            ("antigravity", "desktop"),
        )

    def test_brave_title_disambiguation_and_custom_keywords(self) -> None:
        # 标题同时含两个关键词时取最靠右的站点品牌名
        self.assertEqual(match_brave_title("Compare ChatGPT prompts - Claude - Brave"), "claude")
        self.assertEqual(match_brave_title("Ask about Claude limits - ChatGPT - Brave"), "chatgpt")
        # 避免子串误匹配（如 nonclaude123）
        self.assertIsNone(match_brave_title("nonclaude123 - Brave"))
        # 支持自定义关键词
        custom = {"claude": ["claude", "anthropic console"], "chatgpt": ["chatgpt", "openai"]}
        self.assertEqual(match_brave_title("Anthropic Console - Brave", custom), "claude")

    def test_follow_mode_visibility_rules(self) -> None:
        bg_antigravity = TargetWindowInfo(
            left=0, top=0, right=1000, bottom=800,
            title="Antigravity", process_name="antigravity.exe",
            is_foreground=False, is_minimized=False, is_top_occluded=False,
            platform_id="antigravity",
        )
        fg_brave_claude = TargetWindowInfo(
            left=0, top=0, right=1000, bottom=800,
            title="Claude - Brave", process_name="brave.exe",
            is_foreground=True, is_minimized=False, is_top_occluded=False,
            platform_id="claude", host_kind="brave",
        )
        bg_brave_claude = TargetWindowInfo(
            left=0, top=0, right=1000, bottom=800,
            title="Claude - Brave", process_name="brave.exe",
            is_foreground=False, is_minimized=False, is_top_occluded=False,
            platform_id="claude", host_kind="brave",
        )

        # all_ai：命中前台显示，切换后台/普通软件(None)隐藏
        self.assertTrue(should_show_hud_for_window(fg_brave_claude, FOLLOW_ALL_AI, False, False))
        self.assertFalse(should_show_hud_for_window(bg_brave_claude, FOLLOW_ALL_AI, False, False))
        self.assertFalse(should_show_hud_for_window(None, FOLLOW_ALL_AI, False, False))
        # 用户点击胶囊自己时保持不闪退
        self.assertTrue(should_show_hud_for_window(bg_brave_claude, FOLLOW_ALL_AI, True, False))
        # 仅随反重力：切离反重力（后台未激活）必须立刻隐藏，前台才显示
        self.assertFalse(should_show_hud_for_window(bg_antigravity, FOLLOW_ANTIGRAVITY_ONLY, False, False))
        fg_antigravity = TargetWindowInfo(
            left=0, top=0, right=1000, bottom=800,
            title="Antigravity", process_name="antigravity.exe",
            is_foreground=True, is_minimized=False, is_top_occluded=False,
            platform_id="antigravity",
        )
        self.assertTrue(should_show_hud_for_window(fg_antigravity, FOLLOW_ANTIGRAVITY_ONLY, False, False))
        # 常驻显示：无目标窗也显示
        self.assertTrue(should_show_hud_for_window(None, FOLLOW_ALWAYS, False, False))

    def test_macos_multi_window_zorder_selection(self) -> None:
        # 模拟 macOS 场景：后台有个 Brave(Claude)，但前台是 Brave(Google 搜索) -> 必须隐藏(None)
        win_list_other_tab = [
            {
                "kCGWindowLayer": 0,
                "kCGWindowAlpha": 1.0,
                "kCGWindowBounds": {"X": 100, "Y": 50, "Width": 1200, "Height": 800},
                "kCGWindowOwnerPID": 200,
                "kCGWindowOwnerName": "Brave Browser",
                "kCGWindowName": "Google Search",
                "kCGWindowNumber": 101,
            },
            {
                "kCGWindowLayer": 0,
                "kCGWindowAlpha": 1.0,
                "kCGWindowBounds": {"X": 200, "Y": 80, "Width": 1200, "Height": 800},
                "kCGWindowOwnerPID": 200,
                "kCGWindowOwnerName": "Brave Browser",
                "kCGWindowName": "Claude",
                "kCGWindowNumber": 102,
            },
        ]
        win, fg_self = select_macos_target_window(
            win_list_other_tab,
            active_pid=200,
            active_bundle_id="com.brave.Browser",
            own_pid=999,
            follow_mode=FOLLOW_ALL_AI,
        )
        self.assertIsNone(win)
        self.assertFalse(fg_self)

        # 前台窗口切换到 ChatGPT Desktop 时正确命中
        win_list_chatgpt = [
            {
                "kCGWindowLayer": 0,
                "kCGWindowAlpha": 1.0,
                "kCGWindowBounds": {"X": 80, "Y": 40, "Width": 1000, "Height": 760},
                "kCGWindowOwnerPID": 300,
                "kCGWindowOwnerName": "ChatGPT",
                "kCGWindowName": "ChatGPT",
                "kCGWindowNumber": 201,
            },
        ] + win_list_other_tab
        win2, _ = select_macos_target_window(
            win_list_chatgpt,
            active_pid=300,
            active_bundle_id="com.openai.chat",
            own_pid=999,
            follow_mode=FOLLOW_ALL_AI,
        )
        self.assertIsNotNone(win2)
        self.assertEqual(win2.platform_id, "chatgpt")
        self.assertEqual(win2.host_kind, "desktop")

    def test_config_migration_and_cycle_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "legacy_true.json"
            p1.write_text(
                json.dumps({"only_with_antigravity": True, "primary_group_keyword": "claude"}),
                encoding="utf-8",
            )
            c1 = HudConfig.load(p1)
            self.assertEqual(c1.follow_mode, FOLLOW_ANTIGRAVITY_ONLY)
            self.assertEqual(c1.get_primary_group("antigravity"), "claude")

            p2 = Path(td) / "legacy_false.json"
            p2.write_text(json.dumps({"only_with_antigravity": False}), encoding="utf-8")
            c2 = HudConfig.load(p2)
            self.assertEqual(c2.follow_mode, FOLLOW_ALWAYS)
            self.assertFalse(c2.only_with_antigravity)

            self.assertEqual(c1.cycle_follow_mode(), FOLLOW_ALWAYS)
            self.assertFalse(c1.only_with_antigravity)
            self.assertEqual(c1.cycle_follow_mode(), FOLLOW_ALL_AI)
            self.assertTrue(c1.only_with_antigravity)
            self.assertEqual(c1.cycle_follow_mode(), FOLLOW_ANTIGRAVITY_ONLY)


if __name__ == "__main__":
    unittest.main()
