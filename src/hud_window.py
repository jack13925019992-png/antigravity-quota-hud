"""融合顶栏算力微雕双层胶囊（基准 236x28，全窗自动微放大，全窗口居中磁吸）与 Apple Popover 明细面板"""
from __future__ import annotations

import logging
import os
import sys
import time
from datetime import datetime, timezone
from typing import Optional

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QPoint,
    QRect,
    QRectF,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .autostart import set_autostart
from .config import HudConfig
from .quota_service import QuotaBucket, QuotaSnapshot
from .theme import (
    ThemePalette,
    ThemeSampleFilter,
    build_menu_stylesheet,
    gauge_colors,
    resolve_palette,
    status_dot_color,
    weekly_gauge_colors,
)
from .window_dock import (
    TargetWindowInfo,
    configure_overlay_window,
    find_antigravity_window,
    inspect_antigravity_window_fast,
)

logger = logging.getLogger(__name__)

# 常规/半屏基准微雕胶囊尺寸
HUD_WIDTH = 236
HUD_HEIGHT = 28
# 全窗（最大化/全屏）时自动微放大尺寸与上限
HUD_FULL_WIDTH = 276
HUD_FULL_HEIGHT = 32
HUD_MAX_WIDTH = 284
HUD_MAX_HEIGHT = 32

# 基准尺寸下的双轨血条参考值（供不变量校验与测试使用）
GAUGE_LEFT = 12
GAUGE_WIDTH = 212  # x = 12..224
TWIN_TRACK_HEIGHT_BASE = 2.5
TWIN_TRACK_GAP_BASE = 2.2

# 磁吸捕获力场半径（逻辑像素）
MAGNET_SNAP_X_RADIUS = 104
MAGNET_SNAP_Y_RADIUS = 56
MAGNET_DEADZONE_X = 16
MAGNET_DEADZONE_Y = 12


def _ui_font_family() -> str:
    if sys.platform == "win32":
        return "Microsoft YaHei UI"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Sans Serif"


def _even_round(val: float) -> int:
    return int(round(val / 2.0) * 2)


def compute_twin_track_layout(hud_w: float, hud_h: float) -> dict[str, float]:
    """计算等宽双生光纤轨几何布局（5H 上轨与 Weekly 下轨严格等高对称）"""
    scale_w = float(hud_w) / float(HUD_WIDTH)
    scale_h = float(hud_h) / float(HUD_HEIGHT)
    pad_x = round(12.0 * scale_w, 1)
    gauge_w = max(80.0, float(hud_w) - pad_x * 2.0)
    track_h = round(TWIN_TRACK_HEIGHT_BASE * scale_h, 2)
    track_gap = round(TWIN_TRACK_GAP_BASE * scale_h, 2)
    main_y = round(18.0 * scale_h, 2)
    wk_y = round(main_y + track_h + track_gap, 2)
    bottom_y = round(wk_y + track_h, 2)
    return {
        "pad_x": pad_x,
        "gauge_w": gauge_w,
        "track_h": track_h,
        "track_gap": track_gap,
        "main_y": main_y,
        "wk_y": wk_y,
        "bottom_y": bottom_y,
    }


def compute_hud_size(
    win_width: int,
    win_height: int,
    screen_width: int = 1920,
    screen_height: int = 1040,
    is_maximized: bool = False,
    is_fullscreen: bool = False,
) -> tuple[int, int, float]:
    """根据宿主窗口尺寸与全窗状态计算胶囊动态逻辑尺寸 (width, height, scale)"""
    sw = max(640, int(screen_width or 1920))
    sh = max(480, int(screen_height or 1040))
    ww = max(0, int(win_width))
    wh = max(0, int(win_height))

    width_ratio = ww / float(sw)
    height_ratio = wh / float(sh)
    is_full_window = bool(
        is_fullscreen
        or is_maximized
        or (ww >= 1200 and width_ratio >= 0.88 and height_ratio >= 0.84)
    )

    if is_full_window:
        target_scale = 1.20 if sw >= 2400 else 1.17
        w = max(HUD_FULL_WIDTH, min(HUD_MAX_WIDTH, _even_round(HUD_WIDTH * target_scale)))
        h = max(HUD_FULL_HEIGHT, min(HUD_MAX_HEIGHT, _even_round(HUD_HEIGHT * (1.0 + (target_scale - 1.0) * 0.85))))
        return w, h, round(w / float(HUD_WIDTH), 3)

    wide_start = 1120
    full_threshold = max(wide_start + 200, int(round(sw * 0.88)))
    if ww > wide_start:
        t = max(0.0, min(1.0, (ww - wide_start) / float(full_threshold - wide_start)))
        scale = 1.0 + 0.09 * t
        w = max(HUD_WIDTH, min(HUD_FULL_WIDTH - 12, _even_round(HUD_WIDTH * scale)))
        h = max(HUD_HEIGHT, min(30, _even_round(HUD_HEIGHT * (1.0 + (scale - 1.0) * 0.82))))
        return w, h, round(w / float(HUD_WIDTH), 3)

    return HUD_WIDTH, HUD_HEIGHT, 1.0


def compute_dock_geometry(
    win_left: int,
    win_top: int,
    win_width: int,
    hud_w: int = HUD_WIDTH,
    dock_offset_x: int = 0,
    platform_name: Optional[str] = None,
    hud_h: int = HUD_HEIGHT,
    is_fullscreen: bool = False,
    is_maximized: bool = False,
) -> tuple[int, int]:
    """以整个宿主窗口的几何正中心为基准，计算零遮挡顶栏居中磁吸位置 (x, y)"""
    plat = platform_name or sys.platform
    if plat == "darwin":
        left_pad, right_pad = (110, 260)
        titlebar_h = 38
    else:
        left_pad, right_pad = (220, 360)
        titlebar_h = 38

    safe_left = win_left + left_pad
    safe_right = win_left + win_width - right_pad

    window_center_x = int(round(win_left + (win_width - hud_w) / 2.0)) + dock_offset_x

    if safe_right - safe_left >= hud_w:
        target_x = max(safe_left, min(window_center_x, safe_right - hud_w))
        target_y = win_top + max(3, (titlebar_h - hud_h) // 2)
    else:
        target_x = win_left + max(8, (win_width - hud_w) // 2)
        target_y = win_top + titlebar_h
    return target_x, target_y


def compute_magnetic_drag_preview(
    raw_x: int,
    raw_y: int,
    anchor_x: int,
    anchor_y: int,
    hud_w: int,
    hud_h: int,
    win_rect: Optional[tuple[int, int, int, int]] = None,
) -> tuple[int, int, float, bool]:
    """计算手动拖动时的磁吸力场牵引预览坐标 (vis_x, vis_y, strength, will_snap)"""
    dx = raw_x - anchor_x
    dy = raw_y - anchor_y

    in_center_zone = abs(dx) <= MAGNET_SNAP_X_RADIUS and abs(dy) <= MAGNET_SNAP_Y_RADIUS
    in_topbar_band = False
    if win_rect is not None:
        wl, _wt, wr, _wb = win_rect
        center_x = raw_x + hud_w / 2.0
        in_topbar_band = (wl <= center_x <= wr) and abs(dy) <= 42

    if not (in_center_zone or in_topbar_band):
        return raw_x, raw_y, 0.0, False

    if abs(dx) <= MAGNET_DEADZONE_X and abs(dy) <= MAGNET_DEADZONE_Y:
        return anchor_x, anchor_y, 1.0, True

    norm = min(1.0, ((dx / 130.0) ** 2 + (dy / 64.0) ** 2) ** 0.5)
    strength = max(0.22, 1.0 - norm * 0.72)
    pull = 0.42 * strength
    vis_x = int(round(raw_x - dx * pull))
    vis_y = int(round(raw_y - dy * pull))
    return vis_x, vis_y, round(strength, 3), True


def _draw_fluid_track(
    painter: QPainter,
    x: float,
    y: float,
    width: float,
    height: float,
    pct: float,
    c_start: str,
    c_end: str,
    track_col: QColor,
    is_dark: bool,
) -> None:
    """绘制纯净全圆角液态光纤轨与右端微高光端点"""
    radius = height / 2.0
    rect = QRectF(x, y, width, height)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    painter.fillPath(path, track_col)

    clamped = max(0.0, min(100.0, float(pct)))
    fill_w = (width * clamped) / 100.0
    if fill_w > 0.5:
        painter.save()
        painter.setClipPath(path)
        grad = QLinearGradient(x, 0.0, x + max(fill_w, 1.0), 0.0)
        grad.setColorAt(0.0, QColor(c_start))
        grad.setColorAt(1.0, QColor(c_end))
        painter.fillRect(QRectF(x, y, fill_w, height), grad)

        # 液面右端加一颗极克制柔白高光点，精准锚定当前水位
        if 2.0 < clamped < 99.5 and fill_w > height:
            tip_d = max(1.6, height * 0.85)
            tip_x = x + fill_w - tip_d * 0.65
            tip_y = y + (height - tip_d) * 0.5
            tip_col = QColor(255, 255, 255, 195 if is_dark else 220)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tip_col)
            painter.drawEllipse(QRectF(tip_x, tip_y, tip_d, tip_d))
        painter.restore()


class FuelGaugeBar(QWidget):
    """纯净液态递减进度条（用于展开面板）：5H 语义绿琥红 / Weekly 冷星光蓝分层"""

    def __init__(
        self,
        bar_width: int = 318,
        bar_height: int = 8,
        bar_kind: str = "5h",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._remaining_pct = 100.0
        self._display_pct = 100.0
        self._bar_kind = bar_kind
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
        is_dark = pal is None or pal.is_dark
        track_color = QColor(255, 255, 255, 26) if is_dark else QColor(15, 23, 42, 22)

        h = float(max(4, self.height() - 4))
        y = float((self.height() - h) / 2.0)
        w = float(self.width())
        pct = max(0.0, min(100.0, self._display_pct))

        if self._bar_kind == "weekly":
            c_start, c_end, _ = weekly_gauge_colors(pct, is_dark=is_dark)
        else:
            c_start, c_end, _ = gauge_colors(pct, is_dark=is_dark)

        _draw_fluid_track(painter, 0.0, y, w, h, pct, c_start, c_end, track_color, is_dark)


def _format_delta_badge(delta_session: float) -> tuple[str, str]:
    """格式化本次会话变化徽章"""
    if delta_session <= -0.1:
        return (f"▼{abs(delta_session):.1f}%", "down")
    if delta_session >= 0.1:
        return (f"▲{delta_session:.1f}%", "up")
    return ("", "flat")


class BucketRowWidget(QFrame):
    """详情面板内的单个配额窗口卡片（展示 0.1% 剩余/已用/本次消耗/重置倒计时与具体时间）"""

    def __init__(self, bar_kind: str = "5h", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette: Optional[ThemePalette] = None
        self._bar_kind = bar_kind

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

        self.bar = FuelGaugeBar(bar_width=318, bar_height=8, bar_kind=bar_kind, parent=self)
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

        if win_low == "weekly":
            _, _, accent = weekly_gauge_colors(bucket.remaining_pct, is_dark=palette.is_dark)
        else:
            _, _, accent = gauge_colors(bucket.remaining_pct, is_dark=palette.is_dark)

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
            f"BucketRowWidget {{ background: {palette.card_bg}; border: 1px solid {palette.card_border}; border-radius: 9px; }}"
        )
        self.title_lbl.setStyleSheet(f"color: {palette.text_primary}; font-size: 12px; font-weight: 600; border: none; background: transparent;")
        self.pct_lbl.setStyleSheet(f"color: {accent}; font-size: 12px; font-weight: 700; border: none; background: transparent;")
        self.used_lbl.setStyleSheet(f"color: {palette.text_secondary}; font-size: 11px; border: none; background: transparent;")
        self.reset_lbl.setStyleSheet(f"color: {palette.text_secondary}; font-size: 11px; border: none; background: transparent;")
        self.delta_lbl.setStyleSheet(f"color: {d_color}; font-size: 11px; font-weight: 600; border: none; background: transparent;")


class DetailPopup(QWidget):
    """Apple Popover 风格展开式全组详细算力仪表盘"""

    refresh_clicked = Signal()
    toggle_dock_clicked = Signal()
    toggle_scope_clicked = Signal()
    cycle_theme_clicked = Signal()
    cycle_interval_clicked = Signal()
    toggle_autostart_clicked = Signal()
    toggle_pin_clicked = Signal()
    select_primary_group_clicked = Signal(str)
    dismiss_requested = Signal()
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
        self.setFixedWidth(376)

        self._palette: Optional[ThemePalette] = None
        self._last_snapshot: Optional[QuotaSnapshot] = None
        self._last_config: Optional[HudConfig] = None
        self._overlay_configured = False
        self._shown_at_ts = 0.0

        self._fade_anim = QVariantAnimation(self)
        self._fade_anim.setDuration(140)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.valueChanged.connect(self._on_fade_value)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 14)
        outer.setSpacing(0)

        self.container = QFrame(self)
        self.container.setObjectName("detailContainer")
        self._shadow_fx = QGraphicsDropShadowEffect(self.container)
        self._shadow_fx.setBlurRadius(22)
        self._shadow_fx.setOffset(0, 6)
        self._shadow_fx.setColor(QColor(0, 0, 0, 140))
        self.container.setGraphicsEffect(self._shadow_fx)
        outer.addWidget(self.container)

        layout = QVBoxLayout(self.container)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.header_title = QLabel("Antigravity 算力详情")
        self.sync_lbl = QLabel("同步中...")
        self.pin_btn = QPushButton("○")
        self.pin_btn.setToolTip("固定面板（不随失焦自动收起）")
        self.pin_btn.setFixedSize(24, 24)
        self.pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_btn.clicked.connect(self.toggle_pin_clicked.emit)

        self.close_btn = QPushButton("✕")
        self.close_btn.setToolTip("收起详情 (Esc)")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.close_clicked.emit)

        header.addWidget(self.header_title)
        header.addStretch(1)
        header.addWidget(self.sync_lbl)
        header.addWidget(self.pin_btn)
        header.addWidget(self.close_btn)
        layout.addLayout(header)

        self.stale_banner = QLabel("")
        self.stale_banner.setWordWrap(True)
        self.stale_banner.hide()
        layout.addWidget(self.stale_banner)

        self.groups_layout = QVBoxLayout()
        self.groups_layout.setContentsMargins(0, 0, 0, 0)
        self.groups_layout.setSpacing(10)
        layout.addLayout(self.groups_layout)

        ctrl_row1 = QHBoxLayout()
        ctrl_row1.setSpacing(6)
        self.dock_btn = QPushButton("◎ 居中磁吸")
        self.scope_btn = QPushButton("◐ 仅随反重力")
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
        self.theme_btn = QPushButton("◑ 主题: 自动")
        self.interval_btn = QPushButton("◷ 60秒")
        self.autostart_btn = QPushButton("↗ 自启: 关")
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

    def _on_fade_value(self, val: object) -> None:
        self.setWindowOpacity(max(0.0, min(1.0, float(val))))

    def show_animated(self, target_pos: QPoint) -> None:
        self._shown_at_ts = time.monotonic()
        self._fade_anim.stop()
        self.setWindowOpacity(0.0)
        self.move(target_pos)
        self.show()
        self.raise_()
        self.activateWindow()
        self._fade_anim.setStartValue(0.0)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def showEvent(self, event: object) -> None:
        super().showEvent(event)
        if not self._overlay_configured:
            self._overlay_configured = True
            configure_overlay_window(int(self.winId()))

    def keyPressEvent(self, event: object) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event: object) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange:
            if (
                not self.isActiveWindow()
                and self.isVisible()
                and self._last_config is not None
                and not self._last_config.detail_pinned
                and (time.monotonic() - self._shown_at_ts) > 0.24
            ):
                self.dismiss_requested.emit()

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

        self._shadow_fx.setColor(QColor(0, 0, 0, 145 if palette.is_dark else 58))
        self.container.setStyleSheet(
            f"#detailContainer {{ background: {palette.panel_bg}; border: 1px solid {palette.panel_border}; border-radius: 13px; }}"
        )
        self.header_title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 13px; font-weight: 700; background: transparent;"
        )
        if refreshing:
            self.sync_lbl.setText("正在同步...")
        elif snapshot and snapshot.ok and snapshot.stale:
            self.sync_lbl.setText(f"缓存 {snapshot.fetched_at.astimezone().strftime('%H:%M')}")
        elif snapshot and snapshot.ok:
            self.sync_lbl.setText(f"更新 {snapshot.fetched_at.astimezone().strftime('%H:%M:%S')}")
        else:
            self.sync_lbl.setText("连接异常")
        self.sync_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 11px; background: transparent;")

        if snapshot and snapshot.ok and snapshot.stale:
            hhmm = snapshot.fetched_at.astimezone().strftime("%H:%M")
            self.stale_banner.setText(f"网络波动 · 当前展示 {hhmm} 缓存数据（可点下方立即刷新重试）")
            banner_bg = "rgba(240, 190, 94, 20)" if palette.is_dark else "rgba(180, 83, 9, 18)"
            banner_fg = "#F0BE5E" if palette.is_dark else "#B45309"
            banner_bd = "rgba(240, 190, 94, 52)" if palette.is_dark else "rgba(180, 83, 9, 48)"
            self.stale_banner.setStyleSheet(
                f"background: {banner_bg}; color: {banner_fg}; border: 1px solid {banner_bd}; "
                f"border-radius: 7px; font-size: 10.5px; padding: 5px 8px;"
            )
            self.stale_banner.show()
        else:
            self.stale_banner.hide()

        def _btn_style(active: bool = False) -> str:
            bg = palette.btn_active_bg if active else palette.btn_bg
            fg = palette.btn_active_text if active else palette.text_secondary
            return (
                f"QPushButton {{ background: {bg}; color: {fg}; border: 1px solid {palette.card_border}; "
                f"border-radius: 7px; font-size: 11px; padding: 2px 6px; }}"
                f"QPushButton:hover {{ background: {palette.btn_hover}; color: {palette.text_primary}; }}"
            )

        self.pin_btn.setText("◉" if config.detail_pinned else "○")
        self.pin_btn.setStyleSheet(_btn_style(config.detail_pinned))
        self.close_btn.setStyleSheet(_btn_style(False))
        self.dock_btn.setText("◎ 居中磁吸" if config.dock_mode == "dock" else "◇ 自由悬浮")
        self.dock_btn.setStyleSheet(_btn_style(config.dock_mode == "dock"))
        self.scope_btn.setText("◐ 仅随反重力" if config.only_with_antigravity else "◈ 全局常驻")
        self.scope_btn.setStyleSheet(_btn_style(config.only_with_antigravity))
        self.refresh_btn.setStyleSheet(_btn_style(False))

        theme_names = {"auto": "自动(随软件)", "dark": "深色", "light": "浅色"}
        self.theme_btn.setText(f"◑ {theme_names.get(config.theme, '自动')}")
        self.theme_btn.setStyleSheet(_btn_style(config.theme == "auto"))
        self.interval_btn.setText(f"◷ {config.refresh_seconds}秒")
        self.interval_btn.setStyleSheet(_btn_style(False))
        self.autostart_btn.setText("↗ 自启: 开" if config.autostart else "↗ 自启: 关")
        self.autostart_btn.setStyleSheet(_btn_style(config.autostart))

        self._clear_groups()
        if not snapshot:
            lbl = QLabel("正在读取官方算力数据...")
            lbl.setStyleSheet(f"color: {palette.text_secondary}; font-size: 12px; padding: 8px; background: transparent;")
            self.groups_layout.addWidget(lbl)
        elif not snapshot.ok:
            lbl = QLabel(f"读取异常：{snapshot.error}")
            lbl.setWordWrap(True)
            lbl.setStyleSheet("color: #EF4444; font-size: 12px; padding: 8px; background: transparent;")
            self.groups_layout.addWidget(lbl)
        else:
            primary_grp = snapshot.find_primary_group(config.primary_group_keyword)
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

                is_primary = primary_grp is not None and g.name == primary_grp.name
                pin_grp_btn = QPushButton("● 顶栏主显" if is_primary else "设为顶栏")
                pin_grp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                pin_grp_btn.setFixedHeight(20)
                pin_grp_btn.setStyleSheet(
                    f"QPushButton {{ background: {palette.btn_active_bg if is_primary else palette.btn_bg}; "
                    f"color: {palette.btn_active_text if is_primary else palette.text_muted}; "
                    f"border: 1px solid {palette.card_border}; border-radius: 6px; font-size: 10px; padding: 1px 7px; }}"
                    f"QPushButton:hover {{ background: {palette.btn_hover}; color: {palette.text_primary}; }}"
                )
                kw = g.keyword
                pin_grp_btn.clicked.connect(lambda _checked=False, k=kw: self.select_primary_group_clicked.emit(k))
                title_row.addWidget(pin_grp_btn)
                grp_l.addLayout(title_row)

                if g.description:
                    models_text = g.description.replace("Models within this group:", "包含:")
                    m_lbl = QLabel(models_text)
                    m_lbl.setWordWrap(True)
                    m_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 10px; padding-left: 2px; background: transparent;")
                    grp_l.addWidget(m_lbl)

                for b in g.buckets:
                    row = BucketRowWidget(bar_kind=b.window.lower(), parent=grp_box)
                    row.update_bucket(b, palette, now_utc)
                    grp_l.addWidget(row)

                self.groups_layout.addWidget(grp_box)

        self.adjustSize()


def _parse_rgba(rgba_str: str) -> QColor:
    s = rgba_str.strip()
    if s.startswith("rgba(") and s.endswith(")"):
        parts = [int(p.strip()) for p in s[5:-1].split(",")]
        return QColor(parts[0], parts[1], parts[2], parts[3])
    return QColor(s)


class TopBarHud(QWidget):
    """纯矢量自绘 Apple 灵动岛风格微雕双生光纤胶囊（基准 236x28，全窗自动微放大，居中磁吸）"""

    request_refresh = Signal()
    request_manual_refresh = Signal()
    request_quit = Signal()
    target_window_changed = Signal(int)
    window_motion_detected = Signal()

    def __init__(self, config: HudConfig) -> None:
        super().__init__()
        self.config = config
        self._sample_filter = ThemeSampleFilter(confirm_frames=2)
        self._sampled_hex: Optional[str] = None
        self.palette = resolve_palette(config.theme, self._sampled_hex)
        self.snapshot: Optional[QuotaSnapshot] = None
        self.refreshing = False
        self._manual_refreshing = False
        self._own_pid = os.getpid()

        self._hovered = False
        self._dragging = False
        self._press_global = QPoint()
        self._drag_offset = QPoint()
        self._moved_during_drag = False
        self._magnet_pull = 0.0
        self._drag_will_snap = False
        self._overlay_configured = False

        self._last_dock_log = ""
        self._last_theme_log = ""
        self._tracked_hwnd = 0
        self._last_win_rect: Optional[QRect] = None
        self._last_win_full_flag: Optional[bool] = None
        self._last_anchor_pos: Optional[QPoint] = None
        self._last_anchor_size = (HUD_WIDTH, HUD_HEIGHT)
        self._last_color_sample_ts = 0.0
        self._host_movesize_active = False

        # 动画显示的 5H 与 周 剩余百分比
        self._disp_5h = 100.0
        self._disp_wk = 100.0
        self._anim_5h = QVariantAnimation(self)
        self._anim_5h.setDuration(300)
        self._anim_5h.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim_5h.valueChanged.connect(self._on_anim_5h)

        self._anim_wk = QVariantAnimation(self)
        self._anim_wk.setDuration(300)
        self._anim_wk.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim_wk.valueChanged.connect(self._on_anim_wk)

        # 手动刷新时的圆点呼吸动画（后台自动同步不触发）
        self._pulse_phase = 0.0
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setDuration(900)
        self._pulse_anim.setLoopCount(-1)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setKeyValueAt(0.5, 1.0)
        self._pulse_anim.setEndValue(0.0)
        self._pulse_anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._pulse_anim.valueChanged.connect(self._on_pulse_value)

        # 磁吸归位与全窗比例放缩动画
        self._geom_target = QRect(0, 0, HUD_WIDTH, HUD_HEIGHT)
        self._geom_anim = QVariantAnimation(self)
        self._geom_anim.setDuration(185)
        curve = QEasingCurve(QEasingCurve.Type.OutBack)
        curve.setOvershoot(0.52)
        self._geom_anim.setEasingCurve(curve)
        self._geom_anim.valueChanged.connect(self._on_geom_anim_value)

        # 磁吸到位微光脉冲动画
        self._snap_glow = 0.0
        self._glow_anim = QVariantAnimation(self)
        self._glow_anim.setDuration(380)
        self._glow_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._glow_anim.valueChanged.connect(self._on_glow_anim_value)

        self.setWindowTitle("Antigravity Quota HUD")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(HUD_WIDTH, HUD_HEIGHT)
        self.setMaximumSize(HUD_MAX_WIDTH + 16, HUD_MAX_HEIGHT + 8)
        self.resize(HUD_WIDTH, HUD_HEIGHT)
        self.setWindowOpacity(max(0.65, min(1.0, config.opacity)))

        self.detail = DetailPopup()
        self.detail.refresh_clicked.connect(self.request_manual_refresh.emit)
        self.detail.toggle_dock_clicked.connect(self.toggle_dock_mode)
        self.detail.toggle_scope_clicked.connect(self.toggle_scope)
        self.detail.cycle_theme_clicked.connect(self.cycle_theme)
        self.detail.cycle_interval_clicked.connect(self.cycle_interval)
        self.detail.toggle_autostart_clicked.connect(self.toggle_autostart)
        self.detail.toggle_pin_clicked.connect(self.toggle_pin)
        self.detail.select_primary_group_clicked.connect(self.select_primary_group)
        self.detail.dismiss_requested.connect(self.dismiss_detail)
        self.detail.close_clicked.connect(self.hide_detail)

    def showEvent(self, event: object) -> None:
        super().showEvent(event)
        if not self._overlay_configured:
            self._overlay_configured = True
            configure_overlay_window(int(self.winId()))

    def set_host_movesize_active(self, active: bool) -> None:
        self._host_movesize_active = bool(active)

    def _on_anim_5h(self, val: object) -> None:
        self._disp_5h = float(val)
        self.update()

    def _on_anim_wk(self, val: object) -> None:
        self._disp_wk = float(val)
        self.update()

    def _on_pulse_value(self, val: object) -> None:
        self._pulse_phase = float(val)
        self.update()

    def _on_geom_anim_value(self, val: object) -> None:
        if isinstance(val, QRectF):
            r = QRect(
                int(round(val.x())),
                int(round(val.y())),
                max(HUD_WIDTH, int(round(val.width()))),
                max(HUD_HEIGHT, int(round(val.height()))),
            )
            self.setGeometry(r)
            if self.detail.isVisible():
                self._position_detail()
            self.update()

    def _on_glow_anim_value(self, val: object) -> None:
        self._snap_glow = max(0.0, min(1.0, float(val)))
        self.update()

    def _trigger_snap_glow(self) -> None:
        self._glow_anim.stop()
        self._glow_anim.setStartValue(1.0)
        self._glow_anim.setEndValue(0.0)
        self._glow_anim.start()

    def _apply_geometry(self, target: QRect, animate: bool = False, pulse: bool = False) -> None:
        current = self.geometry()
        if current == target and self._geom_anim.state() != QVariantAnimation.State.Running:
            if pulse:
                self._trigger_snap_glow()
            return

        if not animate:
            self._geom_anim.stop()
            self._geom_target = QRect(target)
            if current != target:
                self.setGeometry(target)
                if self.detail.isVisible():
                    self._position_detail()
                self.update()
            if pulse:
                self._trigger_snap_glow()
            return

        if (
            self._geom_anim.state() == QVariantAnimation.State.Running
            and self._geom_target == target
        ):
            return

        self._geom_target = QRect(target)
        self._geom_anim.stop()
        self._geom_anim.setStartValue(QRectF(current))
        self._geom_anim.setEndValue(QRectF(target))
        self._geom_anim.start()
        if pulse:
            self._trigger_snap_glow()

    def _animate_gauges(self, pct_5h: float, pct_wk: float) -> None:
        t5 = max(0.0, min(100.0, pct_5h))
        tw = max(0.0, min(100.0, pct_wk))
        if abs(self._disp_5h - t5) < 0.05:
            self._disp_5h = t5
        else:
            self._anim_5h.stop()
            self._anim_5h.setStartValue(self._disp_5h)
            self._anim_5h.setEndValue(t5)
            self._anim_5h.start()

        if abs(self._disp_wk - tw) < 0.05:
            self._disp_wk = tw
        else:
            self._anim_wk.stop()
            self._anim_wk.setStartValue(self._disp_wk)
            self._anim_wk.setEndValue(tw)
            self._anim_wk.start()

    def _sync_palette(self) -> bool:
        new_pal = resolve_palette(self.config.theme, self._sampled_hex)
        changed = (new_pal.is_dark != self.palette.is_dark) or (new_pal.pill_bg_hex != self.palette.pill_bg_hex)
        self.palette = new_pal
        sig = f"theme={new_pal.name}(host={new_pal.host_surface_hex},pill={new_pal.pill_bg_hex})"
        if sig != self._last_theme_log:
            self._last_theme_log = sig
            logger.info("Theme synchronized: %s", sig)
        return changed

    def set_refreshing(self, flag: bool, manual: bool = False) -> None:
        self.refreshing = flag
        self._manual_refreshing = bool(flag and manual)
        if self._manual_refreshing:
            if self._pulse_anim.state() != QAbstractAnimation.State.Running:
                self._pulse_anim.start()
        else:
            self._pulse_anim.stop()
            self._pulse_phase = 0.0
        self.update()
        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=flag)

    def select_primary_group(self, keyword: str) -> None:
        kw = (keyword or "gemini").strip().lower()
        if kw == self.config.primary_group_keyword:
            return
        self.config.primary_group_keyword = kw
        self.config.save()
        if self.snapshot and self.snapshot.ok:
            primary = self.snapshot.find_primary_group(kw)
            b5 = primary.get_bucket("5h") if primary else None
            bw = primary.get_bucket("weekly") if primary else None
            self._animate_gauges(
                b5.remaining_pct if b5 else 0.0,
                bw.remaining_pct if bw else 0.0,
            )
        self.render_now()

    def update_snapshot(self, snapshot: QuotaSnapshot) -> None:
        self.snapshot = snapshot
        if snapshot.ok:
            primary = snapshot.find_primary_group(self.config.primary_group_keyword)
            b5 = primary.get_bucket("5h") if primary else None
            bw = primary.get_bucket("weekly") if primary else None
            self._animate_gauges(
                b5.remaining_pct if b5 else 0.0,
                bw.remaining_pct if bw else 0.0,
            )
        self.render_now()

    def render_now(self) -> None:
        self._sync_palette()
        self.update()
        self.update_dock_position()
        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)
            self._position_detail()

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        w = float(max(HUD_WIDTH, self.width()))
        h = float(max(HUD_HEIGHT, self.height()))
        scale_w = w / float(HUD_WIDTH)
        scale_h = h / float(HUD_HEIGHT)
        radius = (h - 1.0) / 2.0

        p = self.palette
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        pill_path = QPainterPath()
        pill_path.addRoundedRect(rect, radius, radius)

        bg_color = _parse_rgba(p.pill_hover_bg if self._hovered else p.pill_bg)
        border_color = _parse_rgba(p.pill_border)

        painter.fillPath(pill_path, bg_color)
        painter.setPen(QPen(border_color, 1.0))
        painter.drawPath(pill_path)

        # 顶缘玻璃微雕高光细线（柔和渐变，消除贴纸感）
        hl_col = _parse_rgba(p.pill_inner_highlight)
        if hl_col.alpha() > 0:
            hl_grad = QLinearGradient(radius, 0.0, w - radius, 0.0)
            hl_edge = QColor(hl_col.red(), hl_col.green(), hl_col.blue(), 0)
            hl_grad.setColorAt(0.0, hl_edge)
            hl_grad.setColorAt(0.2, hl_col)
            hl_grad.setColorAt(0.8, hl_col)
            hl_grad.setColorAt(1.0, hl_edge)
            painter.setPen(QPen(hl_grad, 0.85))
            painter.drawLine(
                QPoint(int(round(radius)), 1),
                QPoint(int(round(w - radius)), 1),
            )

        # 磁吸力场与吸附到位银白微光边缘（克制纯白/石墨同色系，拒绝蓝光刺眼）
        glow = max(self._snap_glow, self._magnet_pull * 0.85)
        if glow > 0.02:
            if p.is_dark:
                rim_col = QColor(255, 255, 255, int(round(125 * glow)))
                beacon_col = QColor(255, 255, 255, int(round(205 * glow)))
            else:
                rim_col = QColor(15, 23, 42, int(round(105 * glow)))
                beacon_col = QColor(15, 23, 42, int(round(165 * glow)))
            painter.setPen(QPen(rim_col, 1.25))
            painter.drawPath(pill_path)

            beacon_w = min(w * 0.24, 42.0 * scale_w)
            bx = (w - beacon_w) / 2.0
            painter.setPen(QPen(beacon_col, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPoint(int(round(bx)), 1), QPoint(int(round(bx + beacon_w)), 1))

        now_utc = datetime.now(timezone.utc)
        snap = self.snapshot
        layout = compute_twin_track_layout(w, h)
        pad_x = layout["pad_x"]
        gauge_w = layout["gauge_w"]

        # 确定第一层信息：左侧高信噪比三段式 + 右侧悬停轻显
        dot_color = QColor("#9CA3AF")
        prefix_text = ""
        value_text = "同步官方算力中..."
        suffix_text = ""
        right_text = ""
        right_color = QColor(p.text_secondary)
        pct_5h = self._disp_5h
        pct_wk = self._disp_wk

        if snap and not snap.ok:
            dot_color = QColor("#EF4444")
            value_text = "读取失败 · 点此查看"
            right_text = "↻"
            pct_5h = 0.0
            pct_wk = 0.0
        elif snap and snap.ok:
            primary = snap.find_primary_group(self.config.primary_group_keyword)
            b5 = primary.get_bucket("5h") if primary else None
            bw = primary.get_bucket("weekly") if primary else None
            grp_tag = ""
            if primary and primary.keyword != "gemini":
                grp_tag = "C/G " if "claude" in primary.short_name.lower() else f"{primary.short_name[:4]} "

            if b5:
                dot_hex = status_dot_color(
                    b5.remaining_pct,
                    is_dark=p.is_dark,
                    stale_warn=(snap.stale and snap.consecutive_failures >= 3),
                )
                dot_color = QColor(dot_hex)
                cd5 = b5.format_countdown_short(now_utc)
                prefix_text = f"{grp_tag}5H "
                value_text = f"{b5.remaining_pct:.1f}%"
                suffix_text = f" · {cd5}"

                d_txt, d_kind = _format_delta_badge(b5.delta_session)
                if self._hovered and d_txt:
                    right_text = f"本次 {d_txt}"
                    right_color = QColor(p.delta_down if d_kind == "down" else p.delta_up)
                elif self._hovered and snap.stale:
                    right_text = "缓存"
                    right_color = QColor("#F0BE5E" if p.is_dark else "#B45309")
                elif bw:
                    right_text = f"周 {bw.remaining_pct:.1f}%"
                    if bw.remaining_pct <= 20.0:
                        _, _, wk_accent = weekly_gauge_colors(bw.remaining_pct, is_dark=p.is_dark)
                        right_color = QColor(wk_accent)
                elif d_txt:
                    right_text = d_txt
                    right_color = QColor(p.delta_down if d_kind == "down" else p.delta_up)
            else:
                value_text = "暂无 5H 数据"

        # 排版几何参数
        top_row_y = round(1.2 * scale_h, 2)
        top_row_h = round(15.0 * scale_h, 2)
        dot_d = round(5.5 * (0.65 + 0.35 * scale_h), 2)
        dot_y = top_row_y + (top_row_h - dot_d) / 2.0

        # 状态圆点 + 手动刷新时的轻柔呼吸光环
        if self._manual_refreshing:
            halo_r = dot_d * (0.9 + 0.65 * self._pulse_phase)
            halo_cx = pad_x + dot_d / 2.0
            halo_cy = dot_y + dot_d / 2.0
            halo_grad = QRadialGradient(halo_cx, halo_cy, halo_r)
            c_mid = QColor(dot_color.red(), dot_color.green(), dot_color.blue(), int(round(135 * (1.0 - 0.5 * self._pulse_phase))))
            c_out = QColor(dot_color.red(), dot_color.green(), dot_color.blue(), 0)
            halo_grad.setColorAt(0.2, c_mid)
            halo_grad.setColorAt(1.0, c_out)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(halo_grad)
            painter.drawEllipse(QRectF(halo_cx - halo_r, halo_cy - halo_r, halo_r * 2.0, halo_r * 2.0))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_color)
        painter.drawEllipse(QRectF(pad_x, dot_y, dot_d, dot_d))

        base_pt = round(8.2 * (0.45 + 0.55 * scale_h), 2)
        font_body = QFont(_ui_font_family())
        font_body.setPointSizeF(base_pt)
        font_body.setStyleHint(QFont.StyleHint.SansSerif)
        font_body.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        font_body.setWeight(QFont.Weight.Medium)
        font_body.setHintingPreference(QFont.HintingPreference.PreferFullHinting)

        font_bold = QFont(font_body)
        font_bold.setWeight(QFont.Weight.DemiBold)

        fm_body = QFontMetrics(font_body)
        fm_bold = QFontMetrics(font_bold)
        right_pad_x = pad_x
        right_w = fm_body.horizontalAdvance(right_text) + 2 if right_text else 0

        if right_text:
            painter.setFont(font_body)
            painter.setPen(right_color)
            painter.drawText(
                QRectF(w - right_pad_x - right_w, top_row_y, right_w, top_row_h),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                right_text,
            )

        text_left_x = pad_x + dot_d + round(4.0 * scale_w, 1)
        left_avail_w = max(40.0, w - text_left_x - right_pad_x - (right_w + 4.0 if right_text else 0.0))

        # 左区三段式分层绘制：前缀(次色) + 百分比(主亮色半粗) + 倒计时(次色)
        cur_x = text_left_x
        rem_w = left_avail_w

        if prefix_text and rem_w > 12:
            painter.setFont(font_body)
            painter.setPen(QColor(p.text_secondary))
            pw = min(rem_w, float(fm_body.horizontalAdvance(prefix_text)))
            painter.drawText(
                QRectF(cur_x, top_row_y, pw + 1.0, top_row_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                prefix_text,
            )
            cur_x += pw
            rem_w -= pw

        if value_text and rem_w > 12:
            painter.setFont(font_bold)
            painter.setPen(QColor(p.text_primary))
            val_draw = fm_bold.elidedText(value_text, Qt.TextElideMode.ElideRight, int(rem_w))
            vw = min(rem_w, float(fm_bold.horizontalAdvance(val_draw)))
            painter.drawText(
                QRectF(cur_x, top_row_y, vw + 1.0, top_row_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                val_draw,
            )
            cur_x += vw
            rem_w -= vw

        if suffix_text and rem_w > 14:
            painter.setFont(font_body)
            painter.setPen(QColor(p.text_secondary))
            suf_draw = fm_body.elidedText(suffix_text, Qt.TextElideMode.ElideRight, int(rem_w))
            painter.drawText(
                QRectF(cur_x, top_row_y, rem_w, top_row_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                suf_draw,
            )

        # 第二层：Apple Titanium Monochrome 等宽双生光纤轨（液态霜白 5H + 哑光钛银 Weekly）
        track_col = _parse_rgba(p.track_bg)
        track_h = layout["track_h"]

        c5_start, c5_end, _ = gauge_colors(pct_5h, is_dark=p.is_dark)
        _draw_fluid_track(
            painter,
            pad_x,
            layout["main_y"],
            gauge_w,
            track_h,
            pct_5h,
            c5_start,
            c5_end,
            track_col,
            p.is_dark,
        )

        cw_start, cw_end, _ = weekly_gauge_colors(pct_wk, is_dark=p.is_dark)
        _draw_fluid_track(
            painter,
            pad_x,
            layout["wk_y"],
            gauge_w,
            track_h,
            pct_wk,
            cw_start,
            cw_end,
            track_col,
            p.is_dark,
        )

    def _screen_dpr_for_physical_point(self, px: int, py: int) -> float:
        for scr in QGuiApplication.screens():
            dpr = scr.devicePixelRatio() or 1.0
            g = scr.geometry()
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

    def _to_logical_rect(self, win: TargetWindowInfo) -> tuple[QRect, QRect]:
        if not win.is_physical_px:
            win_q = QRect(win.left, win.top, win.width, win.height)
            if win.work_rect:
                al, at, ar, ab = win.work_rect
                return win_q, QRect(al, at, max(1, ar - al), max(1, ab - at))
            scr = QGuiApplication.screenAt(win_q.center()) or QGuiApplication.primaryScreen()
            area = scr.availableGeometry() if scr else QRect(0, 0, 1920, 1040)
            return win_q, area

        cx = (win.left + win.right) // 2
        cy = (win.top + win.bottom) // 2
        dpr = self._screen_dpr_for_physical_point(cx, cy)
        win_q = QRect(
            int(round(win.left / dpr)),
            int(round(win.top / dpr)),
            int(round(win.width / dpr)),
            int(round(win.height / dpr)),
        )
        if win.work_rect:
            al, at, ar, ab = win.work_rect
            work_q = QRect(
                int(round(al / dpr)),
                int(round(at / dpr)),
                max(1, int(round((ar - al) / dpr))),
                max(1, int(round((ab - at) / dpr))),
            )
            return win_q, work_q
        scr = QGuiApplication.screenAt(win_q.center()) or QGuiApplication.primaryScreen()
        area = scr.availableGeometry() if scr else QRect(0, 0, 1920, 1040)
        return win_q, area

    def _clamp_to_available_screen(
        self, x: int, y: int, w: int, h: int, allow_fullscreen_top: bool = False
    ) -> tuple[int, int]:
        scr = QGuiApplication.screenAt(QPoint(x + w // 2, y + h // 2)) or QGuiApplication.primaryScreen()
        if not scr:
            return x, y
        area = scr.geometry() if allow_fullscreen_top else scr.availableGeometry()
        cx = max(area.left() + 4, min(x, area.right() - w - 4))
        cy = max(area.top() + 2, min(y, area.bottom() - h - 4))
        return cx, cy

    def update_dock_position(self, fast: bool = False, force_animate: bool = False, force_pulse: bool = False) -> None:
        if self._dragging:
            return

        now_ts = time.monotonic()
        need_sample_color = (
            self.config.theme == "auto"
            and not fast
            and not self._host_movesize_active
            and (now_ts - self._last_color_sample_ts >= 1.5)
        )
        excl = None
        if need_sample_color:
            self._last_color_sample_ts = now_ts
            dpr = float(self.devicePixelRatioF() or 1.0)
            excl = (
                int(round(self.x() * dpr)),
                int(round(self.y() * dpr)),
                int(round((self.x() + self.width()) * dpr)),
                int(round((self.y() + self.height()) * dpr)),
            )

        win: Optional[TargetWindowInfo] = None
        fg_is_self = False
        if fast and self._tracked_hwnd:
            win, fg_is_self = inspect_antigravity_window_fast(
                self._tracked_hwnd,
                self._own_pid,
                exclude_phys_rect=excl,
                sample_color=False,
                check_occlusion=(not self._host_movesize_active),
            )
        if win is None:
            win, fg_is_self = find_antigravity_window(
                self._own_pid,
                exclude_phys_rect=excl,
                sample_color=need_sample_color,
                preferred_hwnd=self._tracked_hwnd,
            )

        new_hwnd = win.hwnd if win else 0
        if new_hwnd != self._tracked_hwnd:
            self._tracked_hwnd = new_hwnd
            self.target_window_changed.emit(new_hwnd)

        # 防闪白主题采样滤波
        if win and win.sampled_bg_hex:
            self._sampled_hex = self._sample_filter.feed(win.sampled_bg_hex)
        if self._sync_palette():
            self.update()
            if self.detail.isVisible():
                self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)

        if self.config.only_with_antigravity:
            detail_active = self.detail.isVisible() and self.detail.isActiveWindow()
            win_visible_unoccluded = bool(
                win
                and not win.is_minimized
                and (win.is_foreground or fg_is_self or detail_active or not win.is_top_occluded)
            )
            if not win_visible_unoccluded:
                if self.isVisible():
                    self.hide()
                if self.detail.isVisible() and not self.config.detail_pinned:
                    self.detail.hide()
                return

        was_hidden = not self.isVisible()
        if was_hidden:
            self.show()

        animate_change = force_animate
        pulse_change = force_pulse

        if win and not win.is_minimized:
            rect, work_area = self._to_logical_rect(win)
            hud_w, hud_h, scale = compute_hud_size(
                rect.width(),
                rect.height(),
                screen_width=work_area.width(),
                screen_height=work_area.height(),
                is_maximized=win.is_maximized,
                is_fullscreen=win.is_fullscreen,
            )
            anchor_x, anchor_y = compute_dock_geometry(
                rect.left(),
                rect.top(),
                rect.width(),
                hud_w=hud_w,
                hud_h=hud_h,
                dock_offset_x=self.config.dock_offset_x,
                is_fullscreen=win.is_fullscreen,
                is_maximized=win.is_maximized,
            )
            anchor_x, anchor_y = self._clamp_to_available_screen(
                anchor_x, anchor_y, hud_w, hud_h, allow_fullscreen_top=win.is_fullscreen
            )
            self._last_anchor_pos = QPoint(anchor_x, anchor_y)
            self._last_anchor_size = (hud_w, hud_h)

            prev_rect = self._last_win_rect
            if prev_rect is not None and prev_rect != rect:
                self.window_motion_detected.emit()

            is_full_now = bool(win.is_maximized or win.is_fullscreen)
            if self.config.dock_mode == "dock":
                target_rect = QRect(anchor_x, anchor_y, hud_w, hud_h)

                if prev_rect is not None and not was_hidden and not self._host_movesize_active:
                    width_jump = abs(rect.width() - prev_rect.width())
                    size_changed = (hud_w != self.width()) or (hud_h != self.height())
                    full_toggled = (
                        self._last_win_full_flag is not None
                        and self._last_win_full_flag != is_full_now
                    )
                    if full_toggled or width_jump >= 48 or size_changed:
                        animate_change = True
                        pulse_change = pulse_change or full_toggled or width_jump >= 80

                self._last_win_rect = QRect(rect)
                self._last_win_full_flag = is_full_now

                left_margin = anchor_x - rect.left()
                right_margin = (rect.left() + rect.width()) - (anchor_x + hud_w)
                log_sig = (
                    f"dock:{win.process_name}:{rect.left()},{rect.top()},{rect.width()}x{rect.height()}"
                    f"(max={win.is_maximized},fs={win.is_fullscreen})->"
                    f"hud({anchor_x},{anchor_y},{hud_w}x{hud_h},scale={scale:.2f},"
                    f"L={left_margin},R={right_margin})"
                )
                if log_sig != self._last_dock_log:
                    self._last_dock_log = log_sig
                    logger.info("Window docked: %s", log_sig)

                self._apply_geometry(target_rect, animate=animate_change, pulse=pulse_change)
                return

            self._last_win_rect = QRect(rect)
            self._last_win_full_flag = is_full_now

        if self.config.dock_mode == "float" and self.config.free_pos:
            fw, fh = HUD_WIDTH, HUD_HEIGHT
            fx, fy = self._clamp_to_available_screen(
                int(self.config.free_pos[0]),
                int(self.config.free_pos[1]),
                fw,
                fh,
            )
            self._apply_geometry(QRect(fx, fy, fw, fh), animate=animate_change, pulse=pulse_change)
        else:
            scr = QGuiApplication.primaryScreen()
            area = scr.availableGeometry() if scr else QRect(0, 0, 1280, 720)
            fx = area.left() + (area.width() - HUD_WIDTH) // 2
            fy = area.top() + 6
            self._apply_geometry(QRect(fx, fy, HUD_WIDTH, HUD_HEIGHT), animate=animate_change, pulse=pulse_change)

    def _compute_detail_pos(self) -> QPoint:
        self.detail.adjustSize()
        dx = self.x() + (self.width() - self.detail.width()) // 2
        dy = self.y() + self.height() + 6
        scr = self.screen() or QGuiApplication.primaryScreen()
        if scr:
            area = scr.availableGeometry()
            dx = max(area.left() + 6, min(dx, area.right() - self.detail.width() - 6))
            if dy + self.detail.height() > area.bottom() - 6:
                dy = max(area.top() + 6, self.y() - self.detail.height() - 6)
        return QPoint(dx, dy)

    def _position_detail(self) -> None:
        self.detail.move(self._compute_detail_pos())

    def toggle_detail(self) -> None:
        if self.detail.isVisible():
            self.detail.hide()
        else:
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)
            pos = self._compute_detail_pos()
            self.detail.show_animated(pos)

    def dismiss_detail(self) -> None:
        """失焦或 Esc 自动收起：隐藏面板但保留用户的 detail_pinned 配置"""
        self.detail.hide()

    def hide_detail(self) -> None:
        """点击面板关闭按钮：隐藏面板并解除固定"""
        if self.config.detail_pinned:
            self.config.detail_pinned = False
            self.config.save()
        self.detail.hide()

    def snap_to_dock(self) -> None:
        self.config.dock_mode = "dock"
        self.config.dock_offset_x = 0
        self.config.save()
        self.update_dock_position(fast=False, force_animate=True, force_pulse=True)
        if self.detail.isVisible():
            self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)

    def toggle_dock_mode(self) -> None:
        if self.config.dock_mode == "dock":
            self.config.dock_mode = "float"
            self.config.free_pos = [self.x(), self.y()]
            self.config.save()
            self.update_dock_position(fast=False, force_animate=True, force_pulse=False)
        else:
            self.snap_to_dock()
            return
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

    def enterEvent(self, _event: object) -> None:
        self._hovered = True
        self.update()

    def leaveEvent(self, _event: object) -> None:
        self._hovered = False
        self.update()

    def mousePressEvent(self, event: object) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._geom_anim.stop()
            self._dragging = True
            self._moved_during_drag = False
            self._magnet_pull = 0.0
            self._drag_will_snap = False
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
                raw_x = gpos.x() - self._drag_offset.x()
                raw_y = gpos.y() - self._drag_offset.y()
                nx, ny = raw_x, raw_y
                if self._last_anchor_pos is not None:
                    wr = (
                        (
                            self._last_win_rect.left(),
                            self._last_win_rect.top(),
                            self._last_win_rect.left() + self._last_win_rect.width(),
                            self._last_win_rect.top() + self._last_win_rect.height(),
                        )
                        if self._last_win_rect is not None
                        else None
                    )
                    nx, ny, strength, will_snap = compute_magnetic_drag_preview(
                        raw_x,
                        raw_y,
                        self._last_anchor_pos.x(),
                        self._last_anchor_pos.y(),
                        self.width(),
                        self.height(),
                        win_rect=wr,
                    )
                    self._magnet_pull = strength
                    self._drag_will_snap = will_snap
                else:
                    self._magnet_pull = 0.0
                    self._drag_will_snap = False

                nx, ny = self._clamp_to_available_screen(nx, ny, self.width(), self.height(), allow_fullscreen_top=True)
                self.move(nx, ny)
                self.update()
                if self.detail.isVisible():
                    self._position_detail()
            event.accept()

    def mouseReleaseEvent(self, event: object) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            will_snap = self._drag_will_snap
            self._magnet_pull = 0.0
            self._drag_will_snap = False

            if self._moved_during_drag:
                if will_snap and self._last_anchor_pos is not None:
                    self.config.dock_mode = "dock"
                    self.config.dock_offset_x = 0
                    self.config.save()
                    self.update_dock_position(fast=False, force_animate=True, force_pulse=True)
                else:
                    self.config.dock_mode = "float"
                    self.config.free_pos = [self.x(), self.y()]
                    self.config.save()
                    self._apply_geometry(QRect(self.x(), self.y(), HUD_WIDTH, HUD_HEIGHT), animate=True, pulse=False)
                if self.detail.isVisible():
                    self.detail.render(self.snapshot, self.config, self.palette, refreshing=self.refreshing)
            else:
                self.toggle_detail()
            event.accept()

    def _show_context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        menu.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint)
        menu.setStyleSheet(build_menu_stylesheet(self.palette))

        act_refresh = QAction("↻ 立即刷新", self)
        act_refresh.triggered.connect(self.request_manual_refresh.emit)
        menu.addAction(act_refresh)

        act_detail = QAction("▾ 展开/收起详细面板", self)
        act_detail.triggered.connect(self.toggle_detail)
        menu.addAction(act_detail)

        menu.addSeparator()

        act_snap = QAction(
            "✓ 居中磁吸反重力顶栏" if self.config.dock_mode == "dock" else "◎ 居中磁吸回反重力顶栏",
            self,
        )
        act_snap.triggered.connect(self.snap_to_dock)
        menu.addAction(act_snap)

        act_scope = QAction(
            "✓ 仅在反重力窗口显示" if self.config.only_with_antigravity else "◐ 切换为仅随反重力显示",
            self,
        )
        act_scope.triggered.connect(self.toggle_scope)
        menu.addAction(act_scope)

        theme_names = {"auto": "自动跟随反重力", "dark": "固定深色", "light": "固定浅色"}
        act_theme = QAction(f"◑ 主题: {theme_names.get(self.config.theme, '自动跟随反重力')}", self)
        act_theme.triggered.connect(self.cycle_theme)
        menu.addAction(act_theme)

        act_auto = QAction(
            "✓ 开机自启（已开启）" if self.config.autostart else "↗ 开启开机自启",
            self,
        )
        act_auto.triggered.connect(self.toggle_autostart)
        menu.addAction(act_auto)

        menu.addSeparator()

        act_quit = QAction("退出 Antigravity Quota HUD", self)
        act_quit.triggered.connect(self.request_quit.emit)
        menu.addAction(act_quit)

        menu.exec(pos)
