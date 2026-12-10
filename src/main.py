"""Antigravity Quota HUD 应用入口与多平台调度/双环托盘/静默容错采集/实时磁吸引擎"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QCursor, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .config import FOLLOW_ALL_AI, HudConfig, get_app_data_dir, get_log_path
from .hud_window import FOLLOW_MODE_LABELS, PLATFORM_DISPLAY_NAMES, TopBarHud
from .providers import (
    BaseQuotaProvider,
    ChatGPTProvider,
    ClaudeProvider,
    ProviderRegistry,
    clear_claude_credentials,
    save_claude_credentials,
)
from .quota_service import QuotaSnapshot
from .theme import build_menu_stylesheet, gauge_colors, status_dot_color, weekly_gauge_colors
from .window_dock import NativeWindowTracker, has_accessibility_permission


SINGLE_INSTANCE_KEY = "antigravity_quota_hud_single_instance_v1"


def _setup_logging() -> None:
    log_path = get_log_path()
    handler = RotatingFileHandler(
        log_path, maxBytes=512 * 1024, backupCount=2, encoding="utf-8"
    )
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[handler],
    )


class FetchWorker(QObject):
    finished = Signal(str, object, bool)

    def __init__(self, provider: BaseQuotaProvider, platform_id: str, manual: bool) -> None:
        super().__init__()
        self._provider = provider
        self._platform_id = platform_id
        self._manual = manual

    def run(self) -> None:
        try:
            snap = self._provider.fetch(force=self._manual)
        except Exception as exc:
            logging.exception("FetchWorker[%s] unexpected error", self._platform_id)
            snap = QuotaSnapshot(
                ok=False,
                fetched_at=datetime.now(timezone.utc),
                error=f"采集异常: {type(exc).__name__}",
                platform_id=self._platform_id,
                provider_name=getattr(self._provider, "display_name", self._platform_id),
            )
        self.finished.emit(self._platform_id, snap, self._manual)


def _draw_tray_icon(
    pct_5h: Optional[float],
    pct_wk: Optional[float] = None,
    is_stale: bool = False,
) -> QIcon:
    """高分屏 Apple Watch 风格单色双环托盘图标（外环 5H 液态霜白，内环 Weekly 哑光钛银，中心在线绿点）"""
    size = 128
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if is_stale:
        painter.setOpacity(0.78)

    bg = QColor("#0B0C0E")
    painter.setBrush(bg)
    painter.setPen(QColor(255, 255, 255, 36))
    painter.drawRoundedRect(8, 8, 112, 112, 32, 32)

    p5 = 100.0 if pct_5h is None else max(0.0, min(100.0, float(pct_5h)))
    _, c5_end, _ = gauge_colors(p5, is_dark=True)
    outer_col = QColor("#9CA3AF") if pct_5h is None else QColor(c5_end)

    pen = painter.pen()
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)

    # 外环（5H）
    pen.setColor(QColor(255, 255, 255, 30))
    pen.setWidth(11)
    painter.setPen(pen)
    painter.drawArc(22, 22, 84, 84, 0, 360 * 16)

    pen.setColor(outer_col)
    painter.setPen(pen)
    span_outer = int(round(-(p5 / 100.0) * 360 * 16))
    painter.drawArc(22, 22, 84, 84, 90 * 16, span_outer)

    # 内环（Weekly）
    pw = p5 if pct_wk is None else max(0.0, min(100.0, float(pct_wk)))
    _, cw_end, _ = weekly_gauge_colors(pw, is_dark=True)
    inner_col = QColor("#6E737D") if pct_wk is None else QColor(cw_end)

    pen.setColor(QColor(255, 255, 255, 22))
    pen.setWidth(9)
    painter.setPen(pen)
    painter.drawArc(41, 41, 46, 46, 0, 360 * 16)

    pen.setColor(inner_col)
    painter.setPen(pen)
    span_inner = int(round(-(pw / 100.0) * 360 * 16))
    painter.drawArc(41, 41, 46, 46, 90 * 16, span_inner)

    # 中心在线生命力微点
    dot_hex = "#8A93A2" if pct_5h is None else status_dot_color(p5, is_dark=True, stale_warn=is_stale)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(dot_hex))
    painter.drawEllipse(58, 58, 12, 12)

    painter.end()
    return QIcon(pix)


def _load_app_icon() -> QIcon:
    """加载应用主图标（优先磁盘/打包内嵌的多尺寸图标，兜底自绘高分屏双环图标）"""
    roots: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    roots.append(Path(__file__).resolve().parent.parent)

    for root in roots:
        for rel in ("assets/app_icon.ico", "assets/app_icon.png"):
            candidate = root / rel
            if candidate.is_file():
                ic = QIcon(str(candidate))
                if not ic.isNull():
                    return ic
    return _draw_tray_icon(78.0, 88.0, is_stale=False)


class HudController(QObject):
    _fetch_result_ready = Signal(str, object, bool)

    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.app = app
        self.config = HudConfig.load()
        self.registry = ProviderRegistry()
        self.hud = TopBarHud(self.config)
        self._win_tracker = NativeWindowTracker()
        self._fetching_platforms: set[str] = set()
        self._active_threads: dict[str, threading.Thread] = {}
        self._shutting_down = False
        self._alerted_levels: dict[str, int] = {}
        self._pending_fast_sync = False
        self._pending_full_sync = False
        self._boost_until_ts = 0.0
        self._last_tray_sig = ""
        self._fetch_result_ready.connect(
            self._on_fetch_finished, Qt.ConnectionType.QueuedConnection
        )

        # 预加载纯本地 ChatGPT 混合估算缓存，确保切换即可秒显
        init_gpt = self.registry.get("chatgpt").fetch(force=False)
        self.registry.set_snapshot("chatgpt", init_gpt)
        self.hud.update_snapshot(init_gpt, platform_id="chatgpt")

        self.hud.request_refresh.connect(lambda: self.trigger_fetch(manual=False))
        self.hud.request_manual_refresh.connect(lambda: self.trigger_fetch(manual=True))
        self.hud.request_quit.connect(self.quit_app)
        self.hud.target_window_changed.connect(self._win_tracker.set_target_hwnd)
        self.hud.window_motion_detected.connect(self._boost_tracking_rate)
        self.hud.platform_changed.connect(self._on_platform_changed)
        self.hud.interval_changed.connect(self._on_interval_changed)
        self.hud.claude_config_updated.connect(self._on_claude_config_updated)
        self.hud.claude_config_cleared.connect(self._on_claude_config_cleared)
        self.hud.chatgpt_record_clicked.connect(self._on_chatgpt_record)
        self.hud.chatgpt_rate_limit_clicked.connect(self._on_chatgpt_rate_limit)
        self.hud.chatgpt_calibrated.connect(self._on_chatgpt_calibrated)
        self.hud.chatgpt_reset_clicked.connect(self._on_chatgpt_reset)

        # 系统托盘（单色符号 + Apple Sequoia 圆角暗色菜单）
        self.tray = QSystemTrayIcon(_draw_tray_icon(None), self)
        self.tray.setToolTip("Antigravity Quota HUD")
        self._tray_menu = QMenu()
        self._tray_menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._tray_menu.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint)
        self._tray_menu.setStyleSheet(build_menu_stylesheet(self.hud.palette))

        self._act_show = QAction("▾ 展开/收起详表", self)
        self._act_show.triggered.connect(self.hud.toggle_detail)
        self._act_refresh = QAction("↻ 立即刷新算力", self)
        self._act_refresh.triggered.connect(lambda: self.trigger_fetch(manual=True))
        self._act_snap = QAction("◎ 居中磁吸回窗口顶栏", self)
        self._act_snap.triggered.connect(self.hud.snap_to_dock)
        self._act_scope = QAction(self._scope_menu_label(), self)
        self._act_scope.triggered.connect(self._toggle_scope_from_tray)
        self._act_quit = QAction("退出", self)
        self._act_quit.triggered.connect(self.quit_app)

        self._tray_menu.addAction(self._act_show)
        self._tray_menu.addAction(self._act_refresh)
        self._tray_menu.addAction(self._act_snap)
        self._tray_menu.addAction(self._act_scope)
        self._tray_menu.addSeparator()
        self._tray_menu.addAction(self._act_quit)
        self.tray.setContextMenu(self._tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        if sys.platform != "darwin" or self.config.show_menu_bar_icon:
            self.tray.show()

        # 原生窗口事件 Hook（Windows 零延迟 WinEvent；macOS 前台切换通知 + 自适应高频巡检）
        self._has_native_hook = self._win_tracker.start(self._on_native_window_event)
        self._idle_poll_ms = 110 if self._has_native_hook else 75
        self._hidden_poll_ms = 260 if self._has_native_hook else 160
        self._boost_poll_ms = 16 if sys.platform == "win32" else 24

        self.dock_timer = QTimer(self)
        self.dock_timer.setInterval(self._idle_poll_ms)
        self.dock_timer.timeout.connect(self._on_dock_timer)
        self.dock_timer.start()

        self.tick_timer = QTimer(self)
        self.tick_timer.setInterval(10_000)
        self.tick_timer.timeout.connect(self._on_tick_timer)
        self.tick_timer.start()

        self.fetch_timer = QTimer(self)
        self.fetch_timer.timeout.connect(self._on_fetch_timer)
        self.fetch_timer.start(self.config.refresh_seconds * 1000)

        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(lambda: self.trigger_fetch(manual=False, platform_id="antigravity"))

        self.app.aboutToQuit.connect(self._win_tracker.stop)

        self.hud.update_dock_position(fast=False)
        QTimer.singleShot(200, lambda: self.trigger_fetch(manual=False, platform_id="antigravity"))

    def _scope_menu_label(self) -> str:
        cur = FOLLOW_MODE_LABELS.get(self.config.follow_mode, "◈ 跟随全部 AI")
        return f"切换跟随模式（{cur}）"

    def _toggle_scope_from_tray(self) -> None:
        self.hud.toggle_scope()
        self._act_scope.setText(self._scope_menu_label())

    def _sync_tray_menu_theme(self) -> None:
        scope_txt = self._scope_menu_label()
        sig = f"{self.hud.palette.is_dark}:{self.hud.palette.text_primary}:{scope_txt}"
        if sig == self._last_tray_sig:
            return
        self._last_tray_sig = sig
        self._tray_menu.setStyleSheet(build_menu_stylesheet(self.hud.palette))
        self._act_scope.setText(scope_txt)

    def _on_interval_changed(self, seconds: int) -> None:
        desired_ms = max(10, int(seconds)) * 1000
        if self.fetch_timer.interval() != desired_ms:
            self.fetch_timer.setInterval(desired_ms)

    def _boost_tracking_rate(self, duration_sec: float = 1.6) -> None:
        self._boost_until_ts = max(self._boost_until_ts, time.monotonic() + duration_sec)
        if self.dock_timer.interval() != self._boost_poll_ms:
            self.dock_timer.setInterval(self._boost_poll_ms)

    def _on_dock_timer(self) -> None:
        now_ts = time.monotonic()
        in_boost = now_ts < self._boost_until_ts
        if in_boost:
            desired = self._boost_poll_ms
        elif not self.hud.isVisible():
            desired = self._hidden_poll_ms
        else:
            desired = self._idle_poll_ms

        if self.dock_timer.interval() != desired:
            self.dock_timer.setInterval(desired)

        self.hud.update_dock_position(fast=in_boost)
        self._sync_tray_menu_theme()

    def _on_tick_timer(self) -> None:
        if self.hud.isVisible() or self.hud.detail.isVisible():
            self.hud.render_now()
            self._sync_tray_menu_theme()

    def _on_native_window_event(self, kind: str, _hwnd: int) -> None:
        if kind == "movesize_start":
            self.hud.set_host_movesize_active(True)
            self._boost_tracking_rate(2.5)
            self._schedule_fast_sync()
        elif kind == "movesize_end":
            self.hud.set_host_movesize_active(False)
            self._boost_tracking_rate(1.2)
            self._schedule_full_sync()
        elif kind == "location":
            self._boost_tracking_rate(1.2)
            self._schedule_fast_sync()
        elif kind == "title":
            self._boost_tracking_rate(0.8)
            self._schedule_full_sync()
        elif kind == "wake":
            logging.info("System wake detected, realigning HUD and refreshing quota")
            self._boost_tracking_rate(2.0)
            self._schedule_full_sync()
            QTimer.singleShot(
                1500,
                lambda: self.trigger_fetch(manual=False, platform_id="antigravity"),
            )
        elif kind == "space":
            self._boost_tracking_rate(1.5)
            self._schedule_full_sync()
        else:
            self._boost_tracking_rate(0.8)
            self._schedule_full_sync()

    def _schedule_fast_sync(self) -> None:
        if self._pending_fast_sync or self._pending_full_sync:
            return
        self._pending_fast_sync = True
        QTimer.singleShot(0, self._flush_fast_sync)

    def _flush_fast_sync(self) -> None:
        self._pending_fast_sync = False
        self.hud.update_dock_position(fast=True)

    def _schedule_full_sync(self) -> None:
        if self._pending_full_sync:
            return
        self._pending_full_sync = True
        QTimer.singleShot(0, self._flush_full_sync)

    def _flush_full_sync(self) -> None:
        self._pending_full_sync = False
        self._pending_fast_sync = False
        self.hud.update_dock_position(fast=False)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        # 严禁点击菜单栏图标自动弹大面板，仅弹出极简兜底菜单
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            if self.tray.isVisible():
                self._tray_menu.popup(QCursor.pos())

    def _on_platform_changed(self, platform_id: str) -> None:
        pid = (platform_id or "antigravity").strip().lower()
        cached = self.registry.get_snapshot(pid)
        if cached is not None:
            self._update_tray_from_snapshot(pid, cached)
        if cached is None or self.registry.can_auto_fetch(pid, self.config.refresh_seconds):
            self.trigger_fetch(manual=False, platform_id=pid)

    def _on_claude_config_updated(self, session_key: str, org_id: str) -> None:
        save_claude_credentials(session_key, org_id)
        prov = self.registry.get("claude")
        if isinstance(prov, ClaudeProvider):
            prov.reset_backoff()
        self.trigger_fetch(manual=True, platform_id="claude")

    def _on_claude_config_cleared(self) -> None:
        clear_claude_credentials()
        prov = self.registry.get("claude")
        if isinstance(prov, ClaudeProvider):
            prov.clear_cached_state()
            if prov.is_configured():
                self.trigger_fetch(manual=True, platform_id="claude")
                return
            snap = prov.build_unconfigured_snapshot()
        else:
            snap = prov.fetch(force=True)
        self.registry.set_snapshot("claude", snap)
        self.hud.update_snapshot(snap, platform_id="claude")
        self._update_tray_from_snapshot("claude", snap)

    def _on_chatgpt_record(self) -> None:
        prov = self.registry.get("chatgpt")
        if isinstance(prov, ChatGPTProvider):
            snap = prov.record_message(1)
            self.registry.set_snapshot("chatgpt", snap)
            self.hud.update_snapshot(snap, platform_id="chatgpt")
            self._update_tray_from_snapshot("chatgpt", snap)

    def _on_chatgpt_rate_limit(self, mins: int) -> None:
        prov = self.registry.get("chatgpt")
        if isinstance(prov, ChatGPTProvider):
            snap = prov.mark_rate_limited(mins)
            self.registry.set_snapshot("chatgpt", snap)
            self.hud.update_snapshot(snap, platform_id="chatgpt")
            self._update_tray_from_snapshot("chatgpt", snap)

    def _on_chatgpt_calibrated(self, payload: dict) -> None:
        prov = self.registry.get("chatgpt")
        if isinstance(prov, ChatGPTProvider):
            snap = prov.calibrate(**payload)
            self.registry.set_snapshot("chatgpt", snap)
            self.hud.update_snapshot(snap, platform_id="chatgpt")
            self._update_tray_from_snapshot("chatgpt", snap)

    def _on_chatgpt_reset(self) -> None:
        prov = self.registry.get("chatgpt")
        if isinstance(prov, ChatGPTProvider):
            snap = prov.reset_window()
            self.registry.set_snapshot("chatgpt", snap)
            self.hud.update_snapshot(snap, platform_id="chatgpt")
            self._update_tray_from_snapshot("chatgpt", snap)

    def _on_fetch_timer(self) -> None:
        desired_ms = self.config.refresh_seconds * 1000
        if self.fetch_timer.interval() != desired_ms:
            self.fetch_timer.setInterval(desired_ms)
        self.trigger_fetch(manual=False, platform_id=self.hud.current_view_platform())

    def trigger_fetch(self, manual: bool = False, platform_id: Optional[str] = None) -> None:
        if self._shutting_down:
            return
        pid = (platform_id or self.hud.current_view_platform()).strip().lower()
        if pid in self._fetching_platforms:
            return
        if not manual and not self.registry.can_auto_fetch(pid, self.config.refresh_seconds):
            return

        provider = self.registry.get(pid)
        self._fetching_platforms.add(pid)
        if pid == self.hud.current_view_platform():
            self.hud.set_refreshing(True, manual=manual)

        def _run_fetch() -> None:
            try:
                snap = provider.fetch(force=manual)
            except Exception as exc:
                logging.exception("FetchWorker[%s] unexpected error", pid)
                snap = QuotaSnapshot(
                    ok=False,
                    fetched_at=datetime.now(timezone.utc),
                    error=f"采集异常: {type(exc).__name__}",
                    platform_id=pid,
                    provider_name=getattr(provider, "display_name", pid),
                )
            finally:
                if self._active_threads.get(pid) is worker_thread:
                    self._active_threads.pop(pid, None)
            if not self._shutting_down:
                self._fetch_result_ready.emit(pid, snap, manual)

        worker_thread = threading.Thread(
            target=_run_fetch,
            name=f"QuotaFetch-{pid}",
            daemon=True,
        )
        self._active_threads[pid] = worker_thread
        worker_thread.start()

    def _update_tray_from_snapshot(self, pid: str, snap: QuotaSnapshot) -> None:
        if pid != self.hud.current_view_platform():
            return
        pname = PLATFORM_DISPLAY_NAMES.get(pid, "AI")
        if not snap.ok:
            self.tray.setIcon(_draw_tray_icon(None))
            self.tray.setToolTip(f"{pname} Quota HUD\n{snap.error}")
            return
        primary = snap.find_primary_group(self.config.get_primary_group(pid))
        b5 = primary.get_bucket("5h") if primary else None
        bw = primary.get_bucket("weekly") if primary else None
        main_b = b5 or bw
        if main_b:
            self.tray.setIcon(
                _draw_tray_icon(
                    main_b.remaining_pct,
                    bw.remaining_pct if (bw and main_b is b5) else None,
                    is_stale=snap.stale,
                )
            )
            wk_line = f"\n周额度剩余: {bw.remaining_pct:.1f}%" if (bw and main_b is b5) else ""
            stale_tag = "（缓存保鲜中）" if snap.stale else ("（估算）" if snap.is_estimated else "")
            self.tray.setToolTip(
                f"{pname} {primary.short_name}{stale_tag}\n"
                f"剩余: {main_b.remaining_pct:.1f}% (已用 {main_b.used_pct:.1f}%)\n"
                f"重置: {main_b.format_countdown_short()}{wk_line}"
            )

    def _on_fetch_finished(self, pid: str, snap: QuotaSnapshot, _manual: bool) -> None:
        self._fetching_platforms.discard(pid)
        self.registry.mark_fetched(pid)
        if pid == self.hud.current_view_platform():
            self.hud.set_refreshing(False, manual=False)
        self._sync_tray_menu_theme()

        if snap.ok:
            if pid == "antigravity":
                self._retry_timer.stop()
            self.registry.set_snapshot(pid, snap)
            self.hud.update_snapshot(snap, platform_id=pid)

            summary_parts = []
            for g in snap.groups:
                b5 = g.get_bucket("5h")
                bw = g.get_bucket("weekly")
                p5 = f"{b5.remaining_pct:.1f}%" if b5 else "--"
                pw = f"{bw.remaining_pct:.1f}%" if bw else "--"
                summary_parts.append(f"{g.short_name}[5h={p5}, wk={pw}]")
            logging.info("Quota[%s] fetched OK: %s", pid, " | ".join(summary_parts))

            self._update_tray_from_snapshot(pid, snap)
            primary = snap.find_primary_group(self.config.get_primary_group(pid))
            b5 = primary.get_bucket("5h") if primary else None
            if b5:
                self._check_low_alert(pid, b5.remaining_pct)
            return

        logging.warning("Quota[%s] fetch failed (streak=%d): %s", pid, snap.consecutive_failures, snap.error)
        provider = self.registry.get(pid)
        stale_snap = provider.build_stale_fallback(snap.error)
        if stale_snap is not None and not snap.needs_config:
            self.registry.set_snapshot(pid, stale_snap)
            self.hud.update_snapshot(stale_snap, platform_id=pid)
            self._update_tray_from_snapshot(pid, stale_snap)
            if pid == "antigravity" and snap.consecutive_failures <= 2 and not self._retry_timer.isActive():
                self._retry_timer.start(10_000)
        else:
            self.registry.set_snapshot(pid, snap)
            self.hud.update_snapshot(snap, platform_id=pid)
            self._update_tray_from_snapshot(pid, snap)

    def _check_low_alert(self, platform_id: str, remaining_pct: float) -> None:
        if not self.config.alert_enabled or not self.tray.isVisible():
            return
        pname = PLATFORM_DISPLAY_NAMES.get(platform_id, "AI")
        cur_level = self._alerted_levels.get(platform_id, 100)
        if remaining_pct >= 25.0:
            self._alerted_levels[platform_id] = 100
            return
        if remaining_pct <= 10.0 and cur_level > 10:
            self._alerted_levels[platform_id] = 10
            self.tray.showMessage(
                f"{pname} 算力即将耗尽",
                f"当前主窗口仅剩 {remaining_pct:.1f}%，请注意切换模型或等待重置。",
                QSystemTrayIcon.MessageIcon.Warning,
                5000,
            )
        elif remaining_pct <= 20.0 and cur_level > 20:
            self._alerted_levels[platform_id] = 20
            self.tray.showMessage(
                f"{pname} 算力提醒",
                f"当前主窗口剩余 {remaining_pct:.1f}%。",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )

    def quit_app(self) -> None:
        self._shutting_down = True
        self._win_tracker.stop()
        self._retry_timer.stop()
        self.dock_timer.stop()
        self.tick_timer.stop()
        self.fetch_timer.stop()
        if self.hud.detail._active_modal is not None:
            try:
                self.hud.detail._active_modal.reject()
            except Exception:
                pass
        for worker_thread in list(self._active_threads.values()):
            if worker_thread.is_alive():
                worker_thread.join(timeout=1.0)
        self.tray.hide()
        self.hud.detail.close()
        self.hud.close()
        self.app.quit()


def _is_already_running() -> bool:
    sock = QLocalSocket()
    sock.connectToServer(SINGLE_INSTANCE_KEY)
    if sock.waitForConnected(250):
        sock.write(b"ping")
        sock.waitForBytesWritten(200)
        sock.disconnectFromServer()
        return True
    return False


def _acquire_single_instance_lock() -> Optional[object]:
    """跨平台非阻塞单实例文件锁（POSIX flock），防止并发竞态双开"""
    if sys.platform == "win32":
        return object()
    try:
        import fcntl

        lock_path = get_app_data_dir() / "hud.lock"
        fp = lock_path.open("a+", encoding="utf-8")
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fp.seek(0)
        fp.truncate()
        fp.write(str(os.getpid()))
        fp.flush()
        return fp
    except OSError:
        return None


def main() -> int:
    _setup_logging()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Antigravity Quota HUD")
    app.setWindowIcon(_load_app_icon())

    lock_handle = _acquire_single_instance_lock()
    if lock_handle is None or _is_already_running():
        logging.info("Another instance is already running, exiting.")
        return 0

    QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
    server = QLocalServer(app)
    server.listen(SINGLE_INSTANCE_KEY)

    logging.info(
        "Starting Antigravity Quota HUD (platform=%s, ax_trusted=%s)",
        sys.platform,
        has_accessibility_permission(),
    )
    controller = HudController(app)

    def _on_new_conn() -> None:
        conn = server.nextPendingConnection()
        if conn:
            conn.close()
        # 二次唤醒仅静默重新贴合，严禁强制显形或弹出详情面板
        controller.hud.update_dock_position(fast=False)

    server.newConnection.connect(_on_new_conn)
    return app.exec()
