"""融合顶栏算力悬浮胶囊（TopBarHud）与全组明细面板（DetailPopup）"""
from __future__ import annotations

import logging
import os
import sys
from datetime import datetime, timezone
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QRect,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .autostart import set_autostart
from .config import HudConfig
from .quota_service import QuotaBucket, QuotaGroup, QuotaSnapshot
from .theme import ThemePalette, gauge_colors, resolve_palette
from .window_dock import TargetWindowInfo, find_antigravity_window

logger = logging.getLogger(__name__)


def _ui_font_family() -> str:
    if sys.platform == "win32":
        return "Microsoft YaHei UI"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Sans Serif"


class FuelGaugeBar(QWidget):
    """血条式递减进度条：剩余越多越长越绿，用得越多肉眼往左缩短露出暗槽"""

    def __init__(
        self,
        bar_width: int = 68,
        bar_height: int = 8,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._remaining_pct = 100.0
        self._display_pct = 100.0
        self._palette: Optional[ThemePalette] = None
        self.setFixedSize(bar_width, bar_height + 4)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(280)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_value)

    def _on_anim_value(self, value: object) -> None:
        self._display_pct = float(value)
        self.update()

    def set_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def set_remaining(self, pct: float, animate: bool = True) -> None:
        target = max(0.0, min(100.0, float(pct)))
        self._remaining_pct = target
        if not animate:
            self._anim.stop()
            self._display_pct = target
            self.update()
            return
        if abs(self._display_pct - target) < 0.05:
            self._display_pct = target
            self.update()
            return
        self._anim.stop()
        self._anim.setStartValue(self._display_pct)
        self._anim.setEndValue(target)
        self._anim.start()

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        pal = self._palette
        track_color = QColor(255, 255, 255, 32) if (pal is None or pal.is_dark) else QColor(15, 23, 42, 24)
        tick_color = QColor(255, 255, 255, 45) if (pal is None or pal.is_dark) else QColor(15, 23, 42, 40)

        h = max(4, self.height() - 4)
        y = (self.height() - h) // 2
        w = self.width()
        radius = h / 2.0

        track_rect = QRect(0, y, w, h)
        track_path = QPainterPath()
        track_path.addRoundedRect(track_rect, radius, radius)
        painter.fillPath(track_path, track_color)

        # 仅在剩余大于 0 时绘制填充血条（从左向右占 remaining_pct%）
        pct = max(0.0, min(100.0, self._display_pct))
        fill_w = (w * pct) / 100.0
        if fill_w > 0.5:
            painter.save()
            painter.setClipPath(track_path)
            c_start, c_end, _ = gauge_colors(pct)
            grad = QLinearGradient(0, 0, max(fill_w, 1.0), 0)
            grad.setColorAt(0.0, QColor(c_start))
            grad.setColorAt(1.0, QColor(c_end))
            painter.fillRect(0, y, int(round(fill_w)), h, grad)
            painter.restore()

        # 25% / 50% / 75% 细微刻度线（便于肉眼判断消耗）
        painter.setPen(QPen(tick_color, 1))
        for ratio in (0.25, 0.5, 0.75):
            tx = int(round(w * ratio))
            painter.drawLine(tx, y + 1, tx, y + h - 1)


def _format_delta_badge(delta_session: float) -> tuple[str, str]:
    """格式化本次会话变化徽章"""
    if delta_session <= -0.1:
        return (f"▼{abs(delta_session):.1f}%", "down")
    if delta_session >= 0.1:
        return (f"▲{delta_session:.1f}%", "up")
    return ("", "flat")


class BucketRowWidget(QFrame):
    """详情面板内的单个配额窗口卡片（展示 0.1% 剩余/已用/本次消耗/重置倒计时与具体时间）"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette: Optional[ThemePalette] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(5)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)

        self.title_lbl = QLabel("--")
        self.pct_lbl = QLabel("--")
        self.used_lbl = QLabel("")
        top_row.addWidget(self.title_lbl)
        top_row.addStretch(1)
        top_row.addWidget(self.used_lbl)
        top_row.addWidget(self.pct_lbl)
        root.addLayout(top_row)

        self.bar = FuelGaugeBar(bar_width=318, bar_height=10, parent=self)
        root.addWidget(self.bar)

        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.setSpacing(8)
        self.reset_lbl = QLabel("--")
        self.delta_lbl = QLabel("")
        bottom_row.addWidget(self.reset_lbl)
        bottom_row.addStretch(1)
        bottom_row.addWidget(self.delta_lbl)
        root.addLayout(bottom_row)

    def update_bucket(self, bucket: QuotaBucket, palette: ThemePalette, now_utc: datetime) -> None:
        self._palette = palette
        win_low = bucket.window.lower()
        win_label = "5 小时滚动限额" if win_low == "5h" else ("每周总额度" if win_low == "weekly" else bucket.name)
        self.title_lbl.setText(win_label)

        _, _, accent = gauge_colors(bucket.remaining_pct)
        self.pct_lbl.setText(f"剩 {bucket.remaining_pct:.1f}%")
        self.used_lbl.setText(f"已用 {bucket.used_pct:.1f}%")

        self.bar.set_theme(palette)
        self.bar.set_remaining(bucket.remaining_pct)

        countdown = bucket.format_countdown_short(now_utc)
        reset_at = bucket.format_reset_local(now_utc)
        if countdown in ("未触发", "--"):
            self.reset_lbl.setText(f"状态: {reset_at}")
        else:
            self.reset_lbl.setText(f"重置: {countdown} 后（{reset_at}）")

        delta_txt, kind = _format_delta_badge(bucket.delta_session)
        if delta_txt:
            self.delta_lbl.setText(f"本次会话 {delta_txt}")
        else:
            self.delta_lbl.setText("本次会话无明显变化")

        d_color = palette.delta_down if kind == "down" else (palette.delta_up if kind == "up" else palette.text_muted)
        self.setStyleSheet(
            f"BucketRowWidget {{ background: {palette.card_bg}; border: 1px solid {palette.card_border}; border-radius: 8px; }}"
        )
        self.title_lbl.setStyleSheet(f"color: {palette.text_primary}; font-size: 12px; font-weight: 600; border: none; background: transparent;")
        self.pct_lbl.setStyleSheet(f"color: {accent}; font-size: 12px; font-weight: 700; border: none; background: transparent;")
        self.used_lbl.setStyleSheet(f"color: {palette.text_secondary}; font-size: 11px; border: none; background: transparent;")
        self.reset_lbl.setStyleSheet(f"color: {palette.text_secondary}; font-size: 11px; border: none; background: transparent;")
        self.delta_lbl.setStyleSheet(f"color: {d_color}; font-size: 11px; font-weight: 600; border: none; background: transparent;")


class DetailPopup(QWidget):
    """展开式全组详细算力仪表盘"""

    refresh_clicked = Signal()
    toggle_dock_clicked = Signal()
    toggle_scope_clicked = Signal()
    cycle_theme_clicked = Signal()
    cycle_interval_clicked = Signal()
    toggle_autostart_clicked = Signal()
    toggle_pin_clicked = Signal()
    close_clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Antigravity Quota Detail")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(366)

        self._palette: Optional[ThemePalette] = None
        self._last_snapshot: Optional[QuotaSnapshot] = None
        self._last_config: Optional[HudConfig] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(0)

        self.container = QFrame(self)
        self.container.setObjectName("detailContainer")
        outer.addWidget(self.container)

        layout = QVBoxLayout(self.container)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        # Header
        header = QHBoxLayout()
        header.setSpacing(6)
        self.header_title = QLabel("Antigravity 实时算力详情")
        self.sync_lbl = QLabel("同步中...")
        self.pin_btn = QPushButton("📌")
        self.pin_btn.setToolTip("固定/取消固定展开面板")
        self.pin_btn.setFixedSize(24, 24)
        self.pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_btn.clicked.connect(self.toggle_pin_clicked.emit)

        self.close_btn = QPushButton("✕")
        self.close_btn.setToolTip("收起详情")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.close_clicked.emit)

        header.addWidget(self.header_title)
        header.addStretch(1)
        header.addWidget(self.sync_lbl)
        header.addWidget(self.pin_btn)
        header.addWidget(self.close_btn)
        layout.addLayout(header)

        # Dynamic groups container
        self.groups_layout = QVBoxLayout()
        self.groups_layout.setContentsMargins(0, 0, 0, 0)
        self.groups_layout.setSpacing(10)
        layout.addLayout(self.groups_layout)

        # Footer quick controls
        ctrl_row1 = QHBoxLayout()
        ctrl_row1.setSpacing(6)
        self.dock_btn = QPushButton("🧲 吸附顶栏")
        self.scope_btn = QPushButton("👁 仅随反重力")
        self.refresh_btn = QPushButton("↻ 立即刷新")
        for btn in (self.dock_btn, self.scope_btn, self.refresh_btn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(26)
        self.dock_btn.clicked.connect(self.toggle_dock_clicked.emit)
        self.scope_btn.clicked.connect(self.toggle_scope_clicked.emit)
        self.refresh_btn.clicked.connect(self.refresh_clicked.emit)
        ctrl_row1.addWidget(self.dock_btn)
        ctrl_row1.addWidget(self.scope_btn)
        ctrl_row1.addWidget(self.refresh_btn)
        layout.addLayout(ctrl_row1)

        ctrl_row2 = QHBoxLayout()
        ctrl_row2.setSpacing(6)
        self.theme_btn = QPushButton("🌗 主题: 自动")
        self.interval_btn = QPushButton("⏱ 60秒")
        self.autostart_btn = QPushButton("🚀 自启: 关")
        for btn in (self.theme_btn, self.interval_btn, self.autostart_btn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(26)
        self.theme_btn.clicked.connect(self.cycle_theme_clicked.emit)
        self.interval_btn.clicked.connect(self.cycle_interval_clicked.emit)
        self.autostart_btn.clicked.connect(self.toggle_autostart_clicked.emit)
        ctrl_row2.addWidget(self.theme_btn)
        ctrl_row2.addWidget(self.interval_btn)
        ctrl_row2.addWidget(self.autostart_btn)
        layout.addLayout(ctrl_row2)

    def _clear_groups(self) -> None:
        while self.groups_layout.count():
            item = self.groups_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def render(self, snapshot: Optional[QuotaSnapshot], config: HudConfig, palette: ThemePalette, refreshing: bool = False) -> None:
        self._palette = palette
        self._last_snapshot = snapshot
        self._last_config = config
        now_utc = datetime.now(timezone.utc)

        self.container.setStyleSheet(
            f"#detailContainer {{ background: {palette.panel_bg}; border: 1px solid {palette.panel_border}; border-radius: 12px; }}"
        )
        self.header_title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 13px; font-weight: 700; background: transparent;"
        )
        if refreshing:
            self.sync_lbl.setText("正在同步...")
        elif snapshot and snapshot.ok:
            self.sync_lbl.setText(f"更新 {snapshot.fetched_at.astimezone().strftime('%H:%M:%S')}")
        else:
            self.sync_lbl.setText("连接异常")
        self.sync_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 11px; background: transparent;")

        def _btn_style(active: bool = False) -> str:
            bg = palette.btn_active_bg if active else palette.btn_bg
            fg = palette.btn_active_text if active else palette.text_secondary
            return (
                f"QPushButton {{ background: {bg}; color: {fg}; border: 1px solid {palette.card_border}; "
                f"border-radius: 6px; font-size: 11px; padding: 2px 6px; }}"
                f"QPushButton:hover {{ background: {palette.btn_hover}; color: {palette.text_primary}; }}"
            )

        self.pin_btn.setStyleSheet(_btn_style(config.detail_pinned))
        self.close_btn.setStyleSheet(_btn_style(False))
        self.dock_btn.setText("🧲 吸附顶栏" if config.dock_mode == "dock" else "🪟 自由悬浮")
        self.dock_btn.setStyleSheet(_btn_style(config.dock_mode == "dock"))
        self.scope_btn.setText("👁 仅随反重力" if config.only_with_antigravity else "📌 全局常驻")
        self.scope_btn.setStyleSheet(_btn_style(config.only_with_antigravity))
        self.refresh_btn.setStyleSheet(_btn_style(False))

        theme_names = {"auto": "自动", "dark": "深色", "light": "浅色"}
        self.theme_btn.setText(f"🌗 主题: {theme_names.get(config.theme, '自动')}")
        self.theme_btn.setStyleSheet(_btn_style(False))
        self.interval_btn.setText(f"⏱ {config.refresh_seconds}秒")
        self.interval_btn.setStyleSheet(_btn_style(False))
        self.autostart_btn.setText("🚀 自启: 开" if config.autostart else "🚀 自启: 关")
        self.autostart_btn.setStyleSheet(_btn_style(config.autostart))

        self._clear_groups()
        if not snapshot:
            lbl = QLabel("正在读取官方算力数据...")
            lbl.setStyleSheet(f"color: {palette.text_secondary}; font-size: 12px; padding: 8px; background: transparent;")
            self.groups_layout.addWidget(lbl)
        elif not snapshot.ok:
            lbl = QLabel(f"读取异常：{snapshot.error}")
            lbl.setWordWrap(True)
            lbl.setStyleSheet(f"color: #EF4444; font-size: 12px; padding: 8px; background: transparent;")
            self.groups_layout.addWidget(lbl)
        else:
            for g in snapshot.groups:
                grp_box = QWidget(self)
                grp_l = QVBoxLayout(grp_box)
                grp_l.setContentsMargins(0, 0, 0, 0)
                grp_l.setSpacing(5)

                title_row = QHBoxLayout()
                title_row.setContentsMargins(2, 0, 2, 0)
                g_lbl = QLabel(g.name)
                g_lbl.setStyleSheet(f"color: {palette.text_primary}; font-size: 12px; font-weight: 700; background: transparent;")
                title_row.addWidget(g_lbl)
                title_row.addStretch(1)
                grp_l.addLayout(title_row)

                if g.description:
                    models_text = g.description.replace("Models within this group:", "包含:")
                    m_lbl = QLabel(models_text)
                    m_lbl.setWordWrap(True)
                    m_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 10px; padding-left: 2px; background: transparent;")
                    grp_l.addWidget(m_lbl)

                for b in g.buckets:
                    row = BucketRowWidget(grp_box)
                    row.update_bucket(b, palette, now_utc)
                    grp_l.addWidget(row)

                self.groups_layout.addWidget(grp_box)

        self.adjustSize()


class TopBarHud(QWidget):
    """主顶栏融合式悬浮胶囊：默认自动吸附在 Antigravity 顶栏空白区，零遮挡常驻"""

    request_refresh = Signal()
    request_quit = Signal()

    def __init__(self, config: HudConfig) -> None:
        super().__init__()
        self.config = config
        self.palette = resolve_palette(config.theme)
        self.snapshot: Optional[QuotaSnapshot] = None
        self.refreshing = False
        self._own_pid = os.getpid()

        self._dragging = False
        self._press_global = QPoint()
        self._drag_offset = QPoint()
        self._moved_during_drag = False
        self._last_dock_log = ""

        self.setWindowTitle("Antigravity Quota HUD")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFont(QFont(_ui_font_family(), 9))
        self.setWindowOpacity(max(0.6, min(1.0, config.opacity)))

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.pill = QFrame(self)
        self.pill.setObjectName("hudPill")
        self.pill.setFixedHeight(32)
        outer.addWidget(self.pill)

        row = QHBoxLayout(self.pill)
        row.setContentsMargins(10, 3, 8, 3)
        row.setSpacing(6)

        # 状态点
        self.status_dot = QLabel("●")
        self.status_dot.setFixedWidth(10)
        row.addWidget(self.status_dot)

        # 5H 区块
        self.lbl_5h_tag = QLabel("5H")
        self.bar_5h = FuelGaugeBar(bar_width=52, bar_height=7, parent=self.pill)
        self.lbl_5h_val = QLabel("加载中...")
        row.addWidget(self.lbl_5h_tag)
        row.addWidget(self.bar_5h)
        row.addWidget(self.lbl_5h_val)

        # 分隔符
        self.sep1 = QLabel("|")
        row.addWidget(self.sep1)

        # 周限额区块
        self.lbl_wk_tag = QLabel("周")
        self.bar_wk = FuelGaugeBar(bar_width=36, bar_height=7, parent=self.pill)
        self.lbl_wk_val = QLabel("--")
        row.addWidget(self.lbl_wk_tag)
        row.addWidget(self.bar_wk)
        row.addWidget(self.lbl_wk_val)

        # 本次会话消耗徽章（有消耗时自动出现）
        self.lbl_delta = QLabel("")
        self.lbl_delta.hide()
        row.addWidget(self.lbl_delta)

        # 快捷按钮
        self.btn_refresh = QPushButton("↻")
        self.btn_refresh.setToolTip("立即刷新算力数据（零消耗）")
        self.btn_refresh.setFixedSize(22, 22)
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.clicked.connect(self.request_refresh.emit)

        self.btn_detail = QPushButton("▾")
        self.btn_detail.setToolTip("展开/收起全模型分组详情")
        self.btn_detail.setFixedSize(22, 22)
        self.btn_detail.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_detail.clicked.connect(self.toggle_detail)

        self.btn_snap = QPushButton("🧲")
        self.btn_snap.setToolTip("吸回 Antigravity 顶栏空白处")
        self.btn_snap.setFixedSize(22, 22)
        self.btn_snap.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_snap.clicked.connect(self.snap_to_dock)

        row.addWidget(self.btn_refresh)
        row.addWidget(self.btn_detail)
        row.addWidget(self.btn_snap)

        # 详情弹窗
        self.detail = DetailPopup()
        self.detail.refresh_clicked.connect(self.request_refresh.emit)
        self.detail.toggle_dock_clicked.connect(self.toggle_dock_mode)
        self.detail.toggle_scope_clicked.connect(self.toggle_scope)
        self.detail.cycle_theme_clicked.connect(self.cycle_theme)
        self.detail.cycle_interval_clicked.connect(self.cycle_interval)
        self.detail.toggle_autostart_clicked.connect(self.toggle_autostart)
        self.detail.toggle_pin_clicked.connect(self.toggle_pin)
        self.detail.close_clicked.connect(self.hide_detail)

        self._apply_palette()
        self.adjustSize()

    def _apply_palette(self) -> None:
        self.palette = resolve_palette(self.config.theme)
        p = self.palette
        self.pill.setStyleSheet(
            f"#hudPill {{ background: {p.pill_bg}; border: 1px solid {p.pill_border}; border-radius: 16px; }}"
            f"#hudPill:hover {{ background: {p.pill_hover_bg}; }}"
        )
        self.lbl_5h_tag.setStyleSheet(f"color: {p.text_secondary}; font-size: 11px; font-weight: 700; background: transparent;")
        self.lbl_wk_tag.setStyleSheet(f"color: {p.text_secondary}; font-size: 11px; font-weight: 700; background: transparent;")
        self.sep1.setStyleSheet(f"color: {p.divider}; font-size: 11px; background: transparent;")

        btn_css = (
            f"QPushButton {{ background: {p.btn_bg}; color: {p.text_secondary}; border: none; border-radius: 11px; font-size: 12px; }}"
            f"QPushButton:hover {{ background: {p.btn_hover}; color: {p.text_primary}; }}"
        )
        self.btn_refresh.setStyleSheet(btn_css)
        self.btn_detail.setStyleSheet(btn_css)
        self.btn_snap.setStyleSheet(btn_css)
        self.btn_snap.setVisible(self.config.dock_mode != "dock")

    def set_refreshing(self, flag: bool) -> None:
        self.refreshing = flag
        self.btn_refresh.setText("…" if flag else "↻")
        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=flag)

    def update_snapshot(self, snapshot: QuotaSnapshot) -> None:
        self.snapshot = snapshot
        self.render_now()

    def render_now(self) -> None:
        self._apply_palette()
        p = self.palette
        now_utc = datetime.now(timezone.utc)
        snap = self.snapshot

        if not snap:
            self.status_dot.setStyleSheet("color: #9CA3AF; font-size: 10px; background: transparent;")
            self.lbl_5h_val.setText("同步官方算力中...")
            self.lbl_5h_val.setStyleSheet(f"color: {p.text_secondary}; font-size: 11px; background: transparent;")
            self.lbl_wk_val.setText("--")
            self.lbl_wk_val.setStyleSheet(f"color: {p.text_muted}; font-size: 11px; background: transparent;")
            self.lbl_delta.hide()
        elif not snap.ok:
            self.status_dot.setStyleSheet("color: #EF4444; font-size: 10px; background: transparent;")
            self.lbl_5h_val.setText("读取失败(点此查看)")
            self.lbl_5h_val.setStyleSheet("color: #EF4444; font-size: 11px; font-weight: 600; background: transparent;")
            self.bar_5h.set_theme(p)
            self.bar_5h.set_remaining(0.0, animate=False)
            self.bar_wk.set_theme(p)
            self.bar_wk.set_remaining(0.0, animate=False)
            self.lbl_wk_val.setText("--")
            self.lbl_delta.hide()
        else:
            primary = snap.find_primary_group(self.config.primary_group_keyword)
            b5 = primary.get_bucket("5h") if primary else None
            bw = primary.get_bucket("weekly") if primary else None

            if b5:
                _, _, accent5 = gauge_colors(b5.remaining_pct)
                self.status_dot.setStyleSheet(f"color: {accent5}; font-size: 10px; background: transparent;")
                self.bar_5h.set_theme(p)
                self.bar_5h.set_remaining(b5.remaining_pct)
                cd5 = b5.format_countdown_short(now_utc)
                self.lbl_5h_val.setText(
                    f"剩{b5.remaining_pct:.1f}% (用{b5.used_pct:.1f}%) · {cd5}"
                )
                self.lbl_5h_val.setStyleSheet(f"color: {p.text_primary}; font-size: 11px; font-weight: 600; background: transparent;")

                d_txt, kind = _format_delta_badge(b5.delta_session)
                if d_txt:
                    d_col = p.delta_down if kind == "down" else p.delta_up
                    self.lbl_delta.setText(d_txt)
                    self.lbl_delta.setStyleSheet(
                        f"color: {d_col}; font-size: 10px; font-weight: 700; padding: 1px 5px; "
                        f"border-radius: 7px; background: {p.btn_bg};"
                    )
                    self.lbl_delta.show()
                else:
                    self.lbl_delta.hide()
            else:
                self.lbl_5h_val.setText("--")
                self.lbl_delta.hide()

            if bw:
                self.bar_wk.set_theme(p)
                self.bar_wk.set_remaining(bw.remaining_pct)
                cdw = bw.format_countdown_short(now_utc)
                self.lbl_wk_val.setText(f"剩{bw.remaining_pct:.1f}% · {cdw}")
                self.lbl_wk_val.setStyleSheet(f"color: {p.text_secondary}; font-size: 11px; font-weight: 600; background: transparent;")
            else:
                self.lbl_wk_val.setText("--")

        self.btn_detail.setText("▴" if self.detail.isVisible() else "▾")
        self.pill.adjustSize()
        self.adjustSize()
        self.update_dock_position()

        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)
            self._position_detail()

    def _screen_dpr_for_physical_point(self, px: int, py: int) -> float:
        screens = QGuiApplication.screens()
        for scr in screens:
            dpr = scr.devicePixelRatio() or 1.0
            g = scr.geometry()
            # g 在 Qt 里可能是逻辑坐标，换算大致物理边界做匹配
            phys_rect = QRect(
                int(round(g.x() * dpr)),
                int(round(g.y() * dpr)),
                int(round(g.width() * dpr)),
                int(round(g.height() * dpr)),
            )
            if phys_rect.contains(px, py):
                return float(dpr)
        primary = QGuiApplication.primaryScreen()
        return float(primary.devicePixelRatio()) if primary else 1.0

    def _to_logical_rect(self, win: TargetWindowInfo) -> QRect:
        if not win.is_physical_px:
            return QRect(win.left, win.top, win.width, win.height)
        cx = (win.left + win.right) // 2
        cy = (win.top + win.bottom) // 2
        dpr = self._screen_dpr_for_physical_point(cx, cy)
        return QRect(
            int(round(win.left / dpr)),
            int(round(win.top / dpr)),
            int(round(win.width / dpr)),
            int(round(win.height / dpr)),
        )

    def _clamp_to_available_screen(self, x: int, y: int, w: int, h: int) -> tuple[int, int]:
        scr = QGuiApplication.screenAt(QPoint(x + w // 2, y + h // 2)) or QGuiApplication.primaryScreen()
        if not scr:
            return x, y
        area = scr.availableGeometry()
        cx = max(area.left() + 4, min(x, area.right() - w - 4))
        cy = max(area.top() + 2, min(y, area.bottom() - h - 4))
        return cx, cy

    def update_dock_position(self) -> None:
        if self._dragging:
            return

        win, fg_is_self = find_antigravity_window(self._own_pid)
        hud_w = self.width()
        hud_h = self.height()

        if self.config.only_with_antigravity:
            # 只要 Antigravity 存在且未最小化：要么前台是它/本 HUD，要么是并排半屏可见状态时融合在它自己的顶栏上
            is_split_visible = bool(win and not win.is_minimized and win.width <= 1200)
            if not win or win.is_minimized or (not win.is_foreground and not fg_is_self and not is_split_visible):
                if self.isVisible():
                    self.hide()
                if self.detail.isVisible():
                    self.detail.hide()
                return

        if not self.isVisible():
            self.show()

        if self.config.dock_mode == "dock" and win and not win.is_minimized:
            rect = self._to_logical_rect(win)
            # 动态避让左右顶栏内置按钮：适配全屏(>=1200)与半屏(如960px)布局
            if sys.platform == "darwin":
                left_pad, right_pad = (100, 220) if rect.width() < 1200 else (120, 280)
            else:
                left_pad, right_pad = (180, 275) if rect.width() < 1200 else (260, 350)
            safe_left = rect.left() + left_pad
            safe_right = rect.right() - right_pad

            if safe_right - safe_left >= hud_w + 6:
                ideal_x = safe_left + (safe_right - safe_left - hud_w) // 2 + self.config.dock_offset_x
                target_x = max(safe_left, min(ideal_x, safe_right - hud_w))
                target_y = rect.top() + 4
            else:
                # 若极窄窗口，下移到标题栏下方居中偏右避让主内容
                target_x = rect.left() + max(8, min(rect.width() - hud_w - 16, (rect.width() - hud_w) // 2))
                target_y = rect.top() + 38

            target_x, target_y = self._clamp_to_available_screen(target_x, target_y, hud_w, hud_h)
            log_sig = f"dock:{win.process_name}:{rect.left()},{rect.top()},{rect.width()}x{rect.height()}->hud({target_x},{target_y})"
            if log_sig != self._last_dock_log:
                self._last_dock_log = log_sig
                logger.info("Window docked: %s", log_sig)
        elif self.config.dock_mode == "float" and self.config.free_pos:
            target_x, target_y = self._clamp_to_available_screen(
                int(self.config.free_pos[0]),
                int(self.config.free_pos[1]),
                hud_w,
                hud_h,
            )
        else:
            scr = QGuiApplication.primaryScreen()
            area = scr.availableGeometry() if scr else QRect(0, 0, 1280, 720)
            target_x = area.left() + (area.width() - hud_w) // 2
            target_y = area.top() + 6

        if self.x() != target_x or self.y() != target_y:
            self.move(target_x, target_y)
            if self.detail.isVisible():
                self._position_detail()

    def _position_detail(self) -> None:
        self.detail.adjustSize()
        dx = self.x() + (self.width() - self.detail.width()) // 2
        dy = self.y() + self.height() + 6
        scr = self.screen() or QGuiApplication.primaryScreen()
        if scr:
            area = scr.availableGeometry()
            dx = max(area.left() + 6, min(dx, area.right() - self.detail.width() - 6))
            if dy + self.detail.height() > area.bottom() - 6:
                dy = max(area.top() + 6, self.y() - self.detail.height() - 6)
        self.detail.move(dx, dy)

    def toggle_detail(self) -> None:
        if self.detail.isVisible():
            self.detail.hide()
        else:
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)
            self._position_detail()
            self.detail.show()
            self.detail.raise_()
        self.btn_detail.setText("▴" if self.detail.isVisible() else "▾")

    def hide_detail(self) -> None:
        self.config.detail_pinned = False
        self.config.save()
        self.detail.hide()
        self.btn_detail.setText("▾")

    def snap_to_dock(self) -> None:
        self.config.dock_mode = "dock"
        self.config.dock_offset_x = 0
        self.config.save()
        self.btn_snap.setVisible(False)
        self.update_dock_position()
        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)

    def toggle_dock_mode(self) -> None:
        if self.config.dock_mode == "dock":
            self.config.dock_mode = "float"
            self.config.free_pos = [self.x(), self.y()]
        else:
            self.config.dock_mode = "dock"
            self.config.dock_offset_x = 0
        self.config.save()
        self._apply_palette()
        self.update_dock_position()
        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)

    def toggle_scope(self) -> None:
        self.config.only_with_antigravity = not self.config.only_with_antigravity
        self.config.save()
        self.update_dock_position()
        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)

    def cycle_theme(self) -> None:
        order = ["auto", "dark", "light"]
        idx = (order.index(self.config.theme) + 1) % len(order)
        self.config.theme = order[idx]
        self.config.save()
        self.render_now()

    def cycle_interval(self) -> None:
        order = [30, 60, 120]
        cur = self.config.refresh_seconds if self.config.refresh_seconds in order else 60
        self.config.refresh_seconds = order[(order.index(cur) + 1) % len(order)]
        self.config.save()
        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)

    def toggle_autostart(self) -> None:
        target = not self.config.autostart
        if set_autostart(target):
            self.config.autostart = target
            self.config.save()
        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)

    def toggle_pin(self) -> None:
        self.config.detail_pinned = not self.config.detail_pinned
        self.config.save()
        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)

    def mousePressEvent(self, event: object) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._moved_during_drag = False
            self._press_global = event.globalPosition().toPoint()
            self._drag_offset = self._press_global - self.frameGeometry().topLeft()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event: object) -> None:
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            gpos = event.globalPosition().toPoint()
            if (gpos - self._press_global).manhattanLength() > 5:
                self._moved_during_drag = True
            if self._moved_during_drag:
                nx = gpos.x() - self._drag_offset.x()
                ny = gpos.y() - self._drag_offset.y()
                nx, ny = self._clamp_to_available_screen(nx, ny, self.width(), self.height())
                self.move(nx, ny)
                if self.detail.isVisible():
                    self._position_detail()
            event.accept()

    def mouseReleaseEvent(self, event: object) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            if self._moved_during_drag:
                self.config.dock_mode = "float"
                self.config.free_pos = [self.x(), self.y()]
                self.config.save()
                self.btn_snap.setVisible(True)
                if self.detail.isVisible():
                    self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)
            else:
                self.toggle_detail()
            event.accept()

    def _show_context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        act_refresh = QAction("↻ 立即刷新", self)
        act_refresh.triggered.connect(self.request_refresh.emit)
        menu.addAction(act_refresh)

        act_detail = QAction("▾ 展开/收起详细面板", self)
        act_detail.triggered.connect(self.toggle_detail)
        menu.addAction(act_detail)

        menu.addSeparator()

        act_snap = QAction(
            "✓ 自动吸附反重力顶栏" if self.config.dock_mode == "dock" else "🧲 吸附回反重力顶栏",
            self,
        )
        act_snap.triggered.connect(self.snap_to_dock)
        menu.addAction(act_snap)

        act_scope = QAction(
            "✓ 仅在反重力窗口显示" if self.config.only_with_antigravity else "📌 切换为仅随反重力显示",
            self,
        )
        act_scope.triggered.connect(self.toggle_scope)
        menu.addAction(act_scope)

        act_auto = QAction(
            "✓ 开机自启（已开启）" if self.config.autostart else "🚀 开启开机自启",
            self,
        )
        act_auto.triggered.connect(self.toggle_autostart)
        menu.addAction(act_auto)

        menu.addSeparator()

        act_quit = QAction("退出 Antigravity Quota HUD", self)
        act_quit.triggered.connect(self.request_quit.emit)
        menu.addAction(act_quit)

        menu.exec(pos)
