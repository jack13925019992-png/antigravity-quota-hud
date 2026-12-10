"""悬浮算力面板 UI 全控件交互、弹窗层级、防卡死与双端兼容性自动化测试"""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton

from src.config import FOLLOW_ALL_AI, FOLLOW_ALWAYS, FOLLOW_ANTIGRAVITY_ONLY, HudConfig
from src.hud_window import ChatGPTCalibrateDialog, ClaudeConfigDialog, TopBarHud
from src.main import FetchWorker, HudController
from src.providers.base import BaseQuotaProvider
from src.providers.claude import ClaudeProvider
from src.quota_service import QuotaBucket, QuotaGroup, QuotaSnapshot
from src.theme import DARK_PALETTE, detect_system_dark
from src.window_dock import TargetWindowInfo, configure_overlay_window


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


def _make_sample_snapshot(platform_id: str = "antigravity") -> QuotaSnapshot:
    now = datetime.now(timezone.utc)
    if platform_id == "antigravity":
        g1 = QuotaGroup(
            name="Gemini Models",
            description="Models within this group: Gemini 4 Neon, Gemini 4 Carbon",
            buckets=[
                QuotaBucket("g-5h", "5h", "5h", 80.0, 20.0, now + timedelta(hours=3)),
                QuotaBucket("g-wk", "weekly", "weekly", 60.0, 40.0, now + timedelta(days=4)),
            ],
        )
        g2 = QuotaGroup(
            name="Claude and GPT models",
            description="Models within this group: Claude Opus 5.5",
            buckets=[
                QuotaBucket("c-5h", "5h", "5h", 95.0, 5.0, now + timedelta(hours=4)),
            ],
        )
        groups = [g1, g2]
    else:
        groups = [
            QuotaGroup(
                name="Claude Models",
                description="Claude Sonnet / Opus",
                buckets=[
                    QuotaBucket("cl-5h", "5h", "5h", 75.0, 25.0, now + timedelta(hours=2)),
                    QuotaBucket("cl-wk", "weekly", "weekly", 55.0, 45.0, now + timedelta(days=5)),
                ],
            )
        ]
    return QuotaSnapshot(
        ok=True,
        fetched_at=now,
        groups=groups,
        platform_id=platform_id,
        provider_name=platform_id.capitalize(),
    )


class BrokenProvider(BaseQuotaProvider):
    provider_id = "antigravity"
    display_name = "Antigravity"

    def fetch(self, force: bool = False) -> QuotaSnapshot:
        raise RuntimeError("simulated network boom")


class UiInteractionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _get_app()

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._cfg_patcher = patch("src.config.get_config_path", return_value=Path(self._tmpdir.name) / "config.json")
        self._sec_patcher = patch(
            "src.providers.claude.get_provider_secrets_path",
            return_value=Path(self._tmpdir.name) / "secrets.json",
        )
        self._cfg_patcher.start()
        self._sec_patcher.start()

    def tearDown(self) -> None:
        self._cfg_patcher.stop()
        self._sec_patcher.stop()
        self._tmpdir.cleanup()

    def test_top_tabs_pin_close_esc_and_capsule_no_double_bounce(self) -> None:
        cfg = HudConfig()
        hud = TopBarHud(cfg)
        hud.update_snapshot(_make_sample_snapshot("antigravity"), "antigravity")
        hud.update_snapshot(_make_sample_snapshot("claude"), "claude")
        hud.show()
        hud.toggle_detail()
        self.app.processEvents()
        d = hud.detail
        self.assertTrue(d.isVisible())

        # 顶部 3 个 Tab 逐一点击切换
        QTest.mouseClick(d._platform_btns["claude"], Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(hud.current_view_platform(), "claude")
        self.assertTrue(bool(d._platform_btns["claude"].property("active")))

        QTest.mouseClick(d._platform_btns["chatgpt"], Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(hud.current_view_platform(), "chatgpt")

        QTest.mouseClick(d._platform_btns["antigravity"], Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(hud.current_view_platform(), "antigravity")

        # 固定按钮文案与状态回显
        self.assertEqual(d.pin_btn.text(), "○ 固定")
        QTest.mouseClick(d.pin_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertTrue(cfg.detail_pinned)
        self.assertEqual(d.pin_btn.text(), "◉ 已固定")
        self.assertIn("已固定", d.pin_btn.toolTip())

        # 即使已固定，点击右上角 ✕ 必须立即关闭且自动解除固定
        QTest.mouseClick(d.close_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertFalse(d.isVisible())
        self.assertFalse(cfg.detail_pinned)

        # Esc 键关闭面板
        hud.toggle_detail()
        self.app.processEvents()
        self.assertTrue(d.isVisible())
        QTest.keyClick(d, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertFalse(d.isVisible())

        # 验证点击顶部胶囊展开后，模拟失焦紧接着松开点击胶囊不会二次双跳重开
        hud.toggle_detail()
        self.app.processEvents()
        self.assertTrue(d.isVisible())
        QTest.mousePress(hud, Qt.MouseButton.LeftButton, pos=QPoint(20, 10))
        d.dismiss_requested.emit()  # 模拟按下胶囊时面板失焦自动收起
        self.app.processEvents()
        QTest.mouseRelease(hud, Qt.MouseButton.LeftButton, pos=QPoint(20, 10))
        self.app.processEvents()
        self.assertFalse(d.isVisible())

        hud.close()

    def test_bottom_six_buttons_and_primary_group_incremental_stability(self) -> None:
        cfg = HudConfig()
        hud = TopBarHud(cfg)
        hud.update_snapshot(_make_sample_snapshot("antigravity"), "antigravity")
        hud.show()
        hud.toggle_detail()
        self.app.processEvents()
        d = hud.detail

        # 验证内容区「设为顶栏」按钮在多次 render() 后不被销毁重建
        grp_btns_before = [b for b in d.container.findChildren(QPushButton) if b.property("grpPin")]
        self.assertEqual(len(grp_btns_before), 2)
        target_btn = grp_btns_before[1]
        self.assertEqual(target_btn.text(), "设为顶栏")

        # 连续多次渲染刷新（模拟每秒/10秒刷新），按钮实例应保持存活
        for _ in range(3):
            hud._render_detail()
            self.app.processEvents()
        grp_btns_after = [b for b in d.container.findChildren(QPushButton) if b.property("grpPin")]
        self.assertIs(grp_btns_after[1], target_btn)

        QTest.mouseClick(target_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.get_primary_group("antigravity"), "claude")

        # 底部 6 个按钮逐一验证
        # 1. 居中磁吸 -> 自由悬浮 -> 居中磁吸
        QTest.mouseClick(d.dock_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.dock_mode, "float")
        self.assertIn("自由悬浮", d.dock_btn.text())
        QTest.mouseClick(d.dock_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.dock_mode, "dock")

        # 2. 跟随模式三态切换（默认 antigravity_only -> always -> all_ai -> antigravity_only）
        self.assertEqual(cfg.follow_mode, FOLLOW_ANTIGRAVITY_ONLY)
        QTest.mouseClick(d.scope_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.follow_mode, FOLLOW_ALWAYS)
        QTest.mouseClick(d.scope_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.follow_mode, FOLLOW_ALL_AI)
        QTest.mouseClick(d.scope_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.follow_mode, FOLLOW_ANTIGRAVITY_ONLY)

        # 3. 立即刷新加载态与防连点禁用态
        refresh_hits: list[int] = []
        hud.request_manual_refresh.connect(lambda: refresh_hits.append(1))
        QTest.mouseClick(d.refresh_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(len(refresh_hits), 1)
        hud.set_refreshing(True, manual=True)
        self.app.processEvents()
        self.assertFalse(d.refresh_btn.isEnabled())
        self.assertIn("刷新中", d.refresh_btn.text())
        hud.set_refreshing(False, manual=False)
        self.app.processEvents()
        self.assertTrue(d.refresh_btn.isEnabled())
        self.assertEqual(d.refresh_btn.text(), "↻ 立即刷新")

        # 4. 主题三态切换
        QTest.mouseClick(d.theme_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.theme, "dark")
        QTest.mouseClick(d.theme_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.theme, "light")
        QTest.mouseClick(d.theme_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.theme, "auto")

        # 5. 刷新频率切换并立即发出 interval_changed 信号
        intervals: list[int] = []
        hud.interval_changed.connect(intervals.append)
        QTest.mouseClick(d.interval_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.refresh_seconds, 120)
        self.assertEqual(intervals[-1], 120)
        QTest.mouseClick(d.interval_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(cfg.refresh_seconds, 30)

        # 6. 自启开关
        with patch("src.hud_window.set_autostart", return_value=True) as mock_as:
            QTest.mouseClick(d.autostart_btn, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            mock_as.assert_called_once_with(True)
            self.assertTrue(cfg.autostart)
            self.assertIn("自启: 开", d.autostart_btn.text())

        hud.hide_detail()
        hud.close()

    def test_claude_dialog_paste_visibility_validation_save_clear_and_unified_copy(self) -> None:
        # 校验引导文案与按钮文案统一为「只读凭据配置」
        prov = ClaudeProvider(
            secrets_path=Path(self._tmpdir.name) / "secrets.json",
            oauth_path=Path(self._tmpdir.name) / "missing_oauth.json",
        )
        snap = prov.fetch(force=False)
        self.assertFalse(snap.ok)
        self.assertIn("只读凭据配置", snap.hint)
        self.assertNotIn("「只读配置」", snap.hint)

        dlg = ClaudeConfigDialog(DARK_PALETTE)
        self.assertEqual(dlg.windowTitle(), "Claude 只读凭据配置")
        self.assertTrue(bool(dlg.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        self.assertGreaterEqual(dlg.minimumWidth(), 440)
        self.assertEqual(dlg.key_edit.echoMode(), QLineEdit.EchoMode.Password)

        dlg.show()
        self.app.processEvents()

        # 空值保存时展示内联提示而不关闭对话框
        QTest.mouseClick(dlg.save_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertTrue(dlg.isVisible())
        self.assertTrue(dlg.error_lbl.isVisible())

        # 测试剪贴板粘贴与显示/隐藏明文切换
        QApplication.clipboard().setText("sk-ant-sid01-clipboard-token")
        dlg.key_edit.paste()
        self.assertEqual(dlg.key_edit.text(), "sk-ant-sid01-clipboard-token")
        self.assertFalse(dlg.error_lbl.isVisible())

        QTest.mouseClick(dlg.toggle_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(dlg.key_edit.echoMode(), QLineEdit.EchoMode.Normal)
        self.assertEqual(dlg.toggle_btn.text(), "隐藏")
        QTest.mouseClick(dlg.toggle_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(dlg.key_edit.echoMode(), QLineEdit.EchoMode.Password)
        self.assertEqual(dlg.toggle_btn.text(), "显示")

        # 保存并刷新
        QTest.mouseClick(dlg.save_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dlg.session_key, "sk-ant-sid01-clipboard-token")
        self.assertFalse(dlg.cleared)

        # 清除凭据与取消
        dlg2 = ClaudeConfigDialog(DARK_PALETTE)
        dlg2.show()
        QTest.mouseClick(dlg2.clear_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(dlg2.result(), QDialog.DialogCode.Accepted)
        self.assertTrue(dlg2.cleared)

        dlg3 = ClaudeConfigDialog(DARK_PALETTE)
        dlg3.show()
        QTest.mouseClick(dlg3.cancel_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(dlg3.result(), QDialog.DialogCode.Rejected)

    def test_brave_claude_and_antigravity_dock_polling_never_blocks_modal_or_close(self) -> None:
        cfg = HudConfig(follow_mode=FOLLOW_ALL_AI)
        hud = TopBarHud(cfg)
        claude_unconf = ClaudeProvider(
            secrets_path=Path(self._tmpdir.name) / "secrets.json",
            oauth_path=Path(self._tmpdir.name) / "missing_oauth.json",
        ).build_unconfigured_snapshot()
        hud.update_snapshot(claude_unconf, "claude")
        hud.update_snapshot(_make_sample_snapshot("antigravity"), "antigravity")

        brave_win = TargetWindowInfo(
            left=10,
            top=10,
            right=1010,
            bottom=810,
            title="Claude - Brave",
            process_name="brave.exe",
            is_foreground=True,
            is_minimized=False,
            hwnd=1001,
            is_physical_px=False,
            platform_id="claude",
            host_kind="brave",
        )
        agy_win = TargetWindowInfo(
            left=960,
            top=0,
            right=1920,
            bottom=1040,
            title="Antigravity",
            process_name="antigravity.exe",
            is_foreground=True,
            is_minimized=False,
            hwnd=2002,
            is_physical_px=False,
            platform_id="antigravity",
            host_kind="desktop",
        )

        with patch("src.hud_window.find_target_window", return_value=(brave_win, False)):
            hud.update_dock_position()
            hud.toggle_detail()
            self.app.processEvents()
            self.assertEqual(hud.current_view_platform(), "claude")
            self.assertTrue(hud.detail.isVisible())
            self.assertTrue(hud.detail.claude_cfg_btn.isVisible())

            # 打开只读凭据配置弹窗期间，后台切窗口轮询不得隐藏或劫持面板
            seen_modal_flag: list[bool] = []

            def _interact_modal() -> None:
                dlg = hud.detail._active_modal
                self.assertIsNotNone(dlg)
                seen_modal_flag.append(hud.detail.is_modal_open())
                with patch("src.hud_window.find_target_window", return_value=(agy_win, False)):
                    hud.update_dock_position()
                self.assertTrue(hud.detail.isVisible())
                self.assertTrue(dlg.isVisible())
                QTest.mouseClick(dlg.cancel_btn, Qt.MouseButton.LeftButton)

            QTimer.singleShot(60, _interact_modal)
            QTest.mouseClick(hud.detail.claude_cfg_btn, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            self.assertEqual(seen_modal_flag, [True])
            self.assertFalse(hud.detail.is_modal_open())

        # 切换到 Antigravity 后，点击右上角 ✕ 必须可靠关闭
        with patch("src.hud_window.find_target_window", return_value=(agy_win, False)):
            hud.update_dock_position()
            self.app.processEvents()
            self.assertEqual(hud.current_view_platform(), "antigravity")
            QTest.mouseClick(hud.detail.close_btn, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            self.assertFalse(hud.detail.isVisible())

        # 验证 ChatGPTCalibrateDialog 同样具备置顶与可关闭属性
        gpt_dlg = ChatGPTCalibrateDialog(DARK_PALETTE)
        self.assertTrue(bool(gpt_dlg.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        gpt_dlg.show()
        QTest.mouseClick(gpt_dlg.cancel_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(gpt_dlg.result(), QDialog.DialogCode.Rejected)

        hud.close()

    def test_fetch_worker_exception_and_system_dark_cache_and_overlay_api(self) -> None:
        worker = FetchWorker(BrokenProvider(), "antigravity", True)
        results: list[tuple[str, QuotaSnapshot, bool]] = []
        worker.finished.connect(lambda p, s, m: results.append((p, s, m)))
        worker.run()
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0][1].ok)
        self.assertIn("采集异常", results[0][1].error)

        # 测试 detect_system_dark TTL 缓存与 configure_overlay_window 双参数签名兼容
        detect_system_dark(force_refresh=True)
        detect_system_dark(force_refresh=False)
        configure_overlay_window(0, elevated=False)
        configure_overlay_window(0, elevated=True)
        configure_overlay_window(0, elevated=False, non_activating=True)

    def test_hud_controller_threaded_fetch_and_exception_recovery(self) -> None:
        class SequenceProvider(BaseQuotaProvider):
            provider_id = "antigravity"
            display_name = "Antigravity"

            def __init__(self) -> None:
                super().__init__()
                self.calls = 0

            def fetch(self, force: bool = False) -> QuotaSnapshot:
                self.calls += 1
                if self.calls == 2:
                    raise RuntimeError("simulated worker boom")
                snap = _make_sample_snapshot("antigravity")
                self._commit_success_values({"g-5h": 80.0, "g-wk": 60.0}, snap)
                return snap

        seq_provider = SequenceProvider()
        with (
            patch("src.main.NativeWindowTracker.start", return_value=False),
            patch("src.main.TopBarHud.update_dock_position"),
            patch("src.providers.antigravity.AntigravityProvider.fetch", side_effect=seq_provider.fetch),
            patch("src.main.QSystemTrayIcon.show"),
        ):
            ctrl = HudController(self.app)
            ctrl.registry._providers["antigravity"] = seq_provider
            ctrl.fetch_timer.stop()
            ctrl.dock_timer.stop()
            ctrl.tick_timer.stop()
            ctrl._retry_timer.stop()

            def _wait_idle() -> None:
                deadline = time.monotonic() + 3.0
                while (ctrl._fetching_platforms or ctrl._active_threads) and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.app.processEvents()

            # 首次正常拉取 + 一次异常拉取 + 再次正常拉取，均需安全回到主线程并清理状态
            for _ in range(3):
                ctrl.trigger_fetch(manual=True, platform_id="antigravity")
                _wait_idle()

            self.assertEqual(seq_provider.calls, 3)
            self.assertEqual(ctrl._fetching_platforms, set())
            self.assertEqual(ctrl._active_threads, {})
            snap = ctrl.registry.get_snapshot("antigravity")
            self.assertIsNotNone(snap)
            self.assertTrue(snap.ok)

            # 清理控制器资源（避免调用 app.quit 影响后续事件循环）
            ctrl._shutting_down = True
            ctrl._win_tracker.stop()
            ctrl._retry_timer.stop()
            ctrl.dock_timer.stop()
            ctrl.tick_timer.stop()
            ctrl.fetch_timer.stop()
            ctrl.tray.hide()
            ctrl.hud.detail.close()
            ctrl.hud.close()

    def test_zero_auto_expand_on_attach_and_refresh(self) -> None:
        cfg = HudConfig()
        hud = TopBarHud(cfg)
        agy_win = TargetWindowInfo(
            left=867,
            top=46,
            right=1720,
            bottom=1048,
            title="Antigravity",
            process_name="antigravity",
            is_foreground=True,
            is_minimized=False,
            hwnd=312,
            is_physical_px=False,
            platform_id="antigravity",
            host_kind="desktop",
        )
        with patch("src.hud_window.find_target_window", return_value=(agy_win, False)):
            hud.update_dock_position()
            hud.update_snapshot(_make_sample_snapshot("antigravity"), "antigravity")
            self.app.processEvents()
            self.assertTrue(hud.isVisible())
            self.assertFalse(hud.detail.isVisible())

        # 切到其他应用时胶囊与详情均隐藏
        with patch("src.hud_window.find_target_window", return_value=(None, False)):
            hud.update_dock_position()
            self.app.processEvents()
            self.assertFalse(hud.isVisible())
            self.assertFalse(hud.detail.isVisible())
        hud.close()


if __name__ == "__main__":
    unittest.main()
