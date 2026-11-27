"""Antigravity Quota HUD 应用入口与托盘/后台采集调度"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from typing import Optional

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .config import HudConfig, get_log_path
from .hud_window import TopBarHud
from .quota_service import QuotaSnapshot, QuotaTracker
from .theme import gauge_colors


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


def _draw_tray_icon(remaining_pct: Optional[float]) -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    bg = QColor("#111827")
    painter.setBrush(bg)
    painter.setPen(QColor(255, 255, 255, 40))
    painter.drawRoundedRect(4, 4, 56, 56, 16, 16)

    pct = 100.0 if remaining_pct is None else max(0.0, min(100.0, remaining_pct))
    c_start, _, _ = gauge_colors(pct)
    ring_color = QColor("#9CA3AF") if remaining_pct is None else QColor(c_start)

    pen = painter.pen()
    pen.setColor(QColor(255, 255, 255, 36))
    pen.setWidth(7)
    painter.setPen(pen)
    painter.drawArc(14, 14, 36, 36, 0, 360 * 16)

    pen.setColor(ring_color)
    painter.setPen(pen)
    span = int(round(-(pct / 100.0) * 360 * 16))
    painter.drawArc(14, 14, 36, 36, 90 * 16, span)
    painter.end()
    return QIcon(pix)


class HudController(QObject):
    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.app = app
        self.config = HudConfig.load()
        self.tracker = QuotaTracker()
        self.hud = TopBarHud(self.config)
        self._fetching = False
        self._thread: Optional[QThread] = None
        self._worker: Optional[FetchWorker] = None
        self._alerted_level = 100

        self.hud.request_refresh.connect(self.trigger_fetch)
        self.hud.request_quit.connect(self.quit_app)

        # 系统托盘
        self.tray = QSystemTrayIcon(_draw_tray_icon(None), self)
        self.tray.setToolTip("Antigravity Quota HUD")
        self._tray_menu = QMenu()
        self._act_show = QAction("展开/收起详表", self)
        self._act_show.triggered.connect(self.hud.toggle_detail)
        self._act_refresh = QAction("↻ 立即刷新算力", self)
        self._act_refresh.triggered.connect(self.trigger_fetch)
        self._act_snap = QAction("🧲 吸附回反重力顶栏", self)
        self._act_snap.triggered.connect(self.hud.snap_to_dock)
        self._act_scope = QAction("👁 切换仅随反重力 / 全局常驻", self)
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

        # 窗口吸附追踪定时器（150ms 轻量追踪）
        self.dock_timer = QTimer(self)
        self.dock_timer.setInterval(150)
        self.dock_timer.timeout.connect(self.hud.update_dock_position)
        self.dock_timer.start()

        # 前端倒计时重绘定时器（每 10 秒刷新一次倒计时文本）
        self.tick_timer = QTimer(self)
        self.tick_timer.setInterval(10_000)
        self.tick_timer.timeout.connect(self.hud.render_now)
        self.tick_timer.start()

        # 后台数据刷新定时器
        self.fetch_timer = QTimer(self)
        self.fetch_timer.timeout.connect(self._on_fetch_timer)
        self.fetch_timer.start(self.config.refresh_seconds * 1000)

        # 首次展示并立刻拉取一次实时数据
        self.hud.update_dock_position()
        QTimer.singleShot(200, self.trigger_fetch)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.hud.show()
            self.hud.toggle_detail()

    def _on_fetch_timer(self) -> None:
        desired_ms = self.config.refresh_seconds * 1000
        if self.fetch_timer.interval() != desired_ms:
            self.fetch_timer.setInterval(desired_ms)
        self.trigger_fetch()

    def trigger_fetch(self) -> None:
        if self._fetching:
            return
        self._fetching = True
        self.hud.set_refreshing(True)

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
        self.hud.set_refreshing(False)
        self.hud.update_snapshot(snap)

        if snap.ok:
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
            if b5:
                self.tray.setIcon(_draw_tray_icon(b5.remaining_pct))
                self.tray.setToolTip(
                    f"Antigravity {primary.short_name}\n"
                    f"5H 剩余: {b5.remaining_pct:.1f}% (已用 {b5.used_pct:.1f}%)\n"
                    f"重置: {b5.format_countdown_short()}"
                )
                self._check_low_alert(b5.remaining_pct)
        else:
            logging.warning("Quota fetch failed: %s", snap.error)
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
