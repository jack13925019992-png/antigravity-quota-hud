"""Antigravity Quota HUD 应用入口与双环托盘/静默容错采集/实时磁吸事件调度"""
from __future__ import annotations

import logging
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .config import HudConfig, get_log_path
from .hud_window import TopBarHud
from .quota_service import QuotaSnapshot, QuotaTracker
from .theme import build_menu_stylesheet, gauge_colors, status_dot_color, weekly_gauge_colors
from .window_dock import NativeWindowTracker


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
    finished = Signal(object)

    def __init__(self, tracker: QuotaTracker) -> None:
        super().__init__()
        self._tracker = tracker

    def run(self) -> None:
        snap = self._tracker.fetch()
        self.finished.emit(snap)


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
    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.app = app
        self.config = HudConfig.load()
        self.tracker = QuotaTracker()
        self.hud = TopBarHud(self.config)
        self._win_tracker = NativeWindowTracker()
        self._fetching = False
        self._thread: Optional[QThread] = None
        self._worker: Optional[FetchWorker] = None
        self._alerted_level = 100
        self._pending_fast_sync = False
        self._pending_full_sync = False
        self._boost_until_ts = 0.0

        self.hud.request_refresh.connect(lambda: self.trigger_fetch(manual=False))
        self.hud.request_manual_refresh.connect(lambda: self.trigger_fetch(manual=True))
        self.hud.request_quit.connect(self.quit_app)
        self.hud.target_window_changed.connect(self._win_tracker.set_target_hwnd)
        self.hud.window_motion_detected.connect(self._boost_tracking_rate)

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
        self._act_snap = QAction("◎ 居中磁吸回反重力顶栏", self)
        self._act_snap.triggered.connect(self.hud.snap_to_dock)
        self._act_scope = QAction("◐ 切换仅随反重力 / 全局常驻", self)
        self._act_scope.triggered.connect(self.hud.toggle_scope)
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
        self.tray.show()

        # 原生窗口事件 Hook（Windows 零延迟 WinEvent；macOS 走自适应高频巡检）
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
        self._retry_timer.timeout.connect(lambda: self.trigger_fetch(manual=False))

        self.app.aboutToQuit.connect(self._win_tracker.stop)

        self.hud.update_dock_position(fast=False)
        QTimer.singleShot(200, lambda: self.trigger_fetch(manual=False))

    def _sync_tray_menu_theme(self) -> None:
        self._tray_menu.setStyleSheet(build_menu_stylesheet(self.hud.palette))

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
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.hud.show()
            self.hud.toggle_detail()

    def _on_fetch_timer(self) -> None:
        desired_ms = self.config.refresh_seconds * 1000
        if self.fetch_timer.interval() != desired_ms:
            self.fetch_timer.setInterval(desired_ms)
        self.trigger_fetch(manual=False)

    def trigger_fetch(self, manual: bool = False) -> None:
        if self._fetching:
            return
        self._fetching = True
        self.hud.set_refreshing(True, manual=manual)

        self._thread = QThread(self)
        self._worker = FetchWorker(self.tracker)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._on_fetch_finished)
        self._worker.finished.connect(self._thread.quit)
        self._thread.finished.connect(self._cleanup_thread)
        self._thread.start()

    def _cleanup_thread(self) -> None:
        if self._worker:
            self._worker.deleteLater()
            self._worker = None
        if self._thread:
            self._thread.deleteLater()
            self._thread = None

    def _on_fetch_finished(self, snap: QuotaSnapshot) -> None:
        self._fetching = False
        self.hud.set_refreshing(False, manual=False)
        self._sync_tray_menu_theme()

        if snap.ok:
            self._retry_timer.stop()
            self.hud.update_snapshot(snap)
            summary_parts = []
            for g in snap.groups:
                b5 = g.get_bucket("5h")
                bw = g.get_bucket("weekly")
                p5 = f"{b5.remaining_pct:.1f}%" if b5 else "--"
                pw = f"{bw.remaining_pct:.1f}%" if bw else "--"
                summary_parts.append(f"{g.short_name}[5h={p5}, wk={pw}]")
            logging.info("Quota fetched OK: %s", " | ".join(summary_parts))

            primary = snap.find_primary_group(self.config.primary_group_keyword)
            b5 = primary.get_bucket("5h") if primary else None
            bw = primary.get_bucket("weekly") if primary else None
            if b5:
                self.tray.setIcon(_draw_tray_icon(b5.remaining_pct, bw.remaining_pct if bw else None, is_stale=False))
                wk_line = f"\n周额度剩余: {bw.remaining_pct:.1f}%" if bw else ""
                self.tray.setToolTip(
                    f"Antigravity {primary.short_name}\n"
                    f"5H 剩余: {b5.remaining_pct:.1f}% (已用 {b5.used_pct:.1f}%)\n"
                    f"重置: {b5.format_countdown_short()}{wk_line}"
                )
                self._check_low_alert(b5.remaining_pct)
            return

        logging.warning("Quota fetch failed (streak=%d): %s", snap.consecutive_failures, snap.error)
        stale_snap = self.tracker.build_stale_fallback(snap.error)
        if stale_snap is not None:
            self.hud.update_snapshot(stale_snap)
            primary = stale_snap.find_primary_group(self.config.primary_group_keyword)
            b5 = primary.get_bucket("5h") if primary else None
            bw = primary.get_bucket("weekly") if primary else None
            if b5:
                self.tray.setIcon(_draw_tray_icon(b5.remaining_pct, bw.remaining_pct if bw else None, is_stale=True))
                self.tray.setToolTip(
                    f"Antigravity {primary.short_name}（缓存保鲜中）\n"
                    f"5H 剩余: {b5.remaining_pct:.1f}% · 最近同步异常，后台重试中"
                )
            if snap.consecutive_failures <= 2 and not self._retry_timer.isActive():
                self._retry_timer.start(10_000)
        else:
            self.hud.update_snapshot(snap)
            self.tray.setIcon(_draw_tray_icon(None))

    def _check_low_alert(self, remaining_pct: float) -> None:
        if not self.config.alert_enabled:
            return
        if remaining_pct >= 25.0:
            self._alerted_level = 100
            return
        if remaining_pct <= 10.0 and self._alerted_level > 10:
            self._alerted_level = 10
            self.tray.showMessage(
                "Antigravity 算力即将耗尽",
                f"5 小时窗口仅剩 {remaining_pct:.1f}%，请注意切换模型或等待重置。",
                QSystemTrayIcon.MessageIcon.Warning,
                5000,
            )
        elif remaining_pct <= 20.0 and self._alerted_level > 20:
            self._alerted_level = 20
            self.tray.showMessage(
                "Antigravity 算力提醒",
                f"5 小时窗口剩余 {remaining_pct:.1f}%。",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )

    def quit_app(self) -> None:
        self._win_tracker.stop()
        self._retry_timer.stop()
        self.dock_timer.stop()
        self.tick_timer.stop()
        self.fetch_timer.stop()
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


def main() -> int:
    _setup_logging()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Antigravity Quota HUD")
    app.setWindowIcon(_load_app_icon())

    if _is_already_running():
        logging.info("Another instance is already running, exiting.")
        return 0

    QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
    server = QLocalServer(app)
    server.listen(SINGLE_INSTANCE_KEY)

    logging.info("Starting Antigravity Quota HUD (platform=%s)", sys.platform)
    controller = HudController(app)

    def _on_new_conn() -> None:
        conn = server.nextPendingConnection()
        if conn:
            conn.close()
        controller.hud.show()
        controller.hud.raise_()

    server.newConnection.connect(_on_new_conn)
    return app.exec()
