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
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSpinBox,
    QDoubleSpinBox,
    QVBoxLayout,
    QWidget,
)

from .autostart import set_autostart
from .config import (
    FOLLOW_ALL_AI,
    FOLLOW_ALWAYS,
    FOLLOW_ANTIGRAVITY_ONLY,
    HudConfig,
)
from .providers.chatgpt import CHATGPT_PLANS
from .providers.claude import load_claude_credentials
from .quota_service import QuotaBucket, QuotaSnapshot
from .theme import (
    ThemePalette,
    ThemeSampleFilter,
    build_menu_stylesheet,
    gauge_colors,
    hex_color_distance,
    resolve_palette,
    status_dot_color,
    weekly_gauge_colors,
)
from .window_dock import (
    TargetWindowInfo,
    configure_overlay_window,
    find_target_window,
    has_screen_recording_permission,
    inspect_target_window_fast,
    order_overlay_front_no_activate,
    should_show_hud_for_window,
)

PLATFORM_DISPLAY_NAMES: dict[str, str] = {
    "antigravity": "Antigravity",
    "claude": "Claude",
    "chatgpt": "ChatGPT",
}

FOLLOW_MODE_LABELS: dict[str, str] = {
    FOLLOW_ALL_AI: "◈ 跟随全部 AI",
    FOLLOW_ANTIGRAVITY_ONLY: "◐ 仅随反重力",
    FOLLOW_ALWAYS: "◉ 常驻显示",
}

logger = logging.getLogger(__name__)

# 常规/分屏纯小胶囊精简尺寸（自然嵌入 38px 标题栏）
HUD_MIN_WIDTH = 186
HUD_WIDTH = 208
HUD_HEIGHT = 22
# 全窗（最大化/全屏）时温和微放大尺寸与上限
HUD_FULL_WIDTH = 224
HUD_FULL_HEIGHT = 24
HUD_MAX_WIDTH = 232
HUD_MAX_HEIGHT = 24

# 基准尺寸下的双轨血条参考值（供不变量校验与测试使用）
GAUGE_LEFT = 10
GAUGE_WIDTH = 188  # x = 10..198
TWIN_TRACK_HEIGHT_BASE = 1.8
TWIN_TRACK_GAP_BASE = 1.4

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
    pad_x = round(9.5 * scale_w, 1)
    gauge_w = max(80.0, float(hud_w) - pad_x * 2.0)
    track_h = round(TWIN_TRACK_HEIGHT_BASE * scale_h, 2)
    track_gap = round(TWIN_TRACK_GAP_BASE * scale_h, 2)
    main_y = round(float(hud_h) - track_h * 2.0 - track_gap - 2.4 * scale_h, 2)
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
    platform_name: Optional[str] = None,
    left_safe_px: Optional[int] = None,
    right_safe_px: Optional[int] = None,
) -> tuple[int, int, float]:
    """根据宿主窗口尺寸、标题栏安全空白区与全窗状态计算胶囊动态逻辑尺寸 (width, height, scale)"""
    plat = platform_name or sys.platform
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
        w = HUD_MAX_WIDTH if sw >= 2400 else HUD_FULL_WIDTH
        h = HUD_FULL_HEIGHT
        return w, h, round(w / float(HUD_WIDTH), 3)

    wide_start = 1120
    full_threshold = max(wide_start + 200, int(round(sw * 0.88)))
    if ww > wide_start:
        t = max(0.0, min(1.0, (ww - wide_start) / float(full_threshold - wide_start)))
        scale = 1.0 + 0.06 * t
        w = max(HUD_WIDTH, min(HUD_FULL_WIDTH - 4, _even_round(HUD_WIDTH * scale)))
        h = max(HUD_HEIGHT, min(HUD_FULL_HEIGHT, _even_round(HUD_HEIGHT * (1.0 + (scale - 1.0) * 0.85))))
        return w, h, round(w / float(HUD_WIDTH), 3)

    # 分屏/窄窗下若可用标题栏空白区略小于标准宽度，自动轻微收紧内边距（最低 HUD_MIN_WIDTH）
    if plat == "darwin" and ww > 0:
        base_left = 390 if left_safe_px is None else int(left_safe_px)
        base_right = 155 if right_safe_px is None else int(right_safe_px)
        eff_left = min(base_left, max(240, int(ww * 0.44))) if ww < 760 else base_left
        avail_w = ww - eff_left - base_right
        if avail_w < HUD_WIDTH:
            compact_w = max(HUD_MIN_WIDTH, min(HUD_WIDTH, _even_round(max(HUD_MIN_WIDTH, avail_w))))
            return compact_w, HUD_HEIGHT, round(compact_w / float(HUD_WIDTH), 3)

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
    dock_offset_y: int = 0,
    left_safe_px: Optional[int] = None,
    right_safe_px: Optional[int] = None,
) -> tuple[int, int]:
    """以宿主窗口几何中心为基准，结合左右标题栏安全避让区计算零遮挡居中吸附位置 (x, y)"""
    plat = platform_name or sys.platform
    if plat == "darwin":
        titlebar_h = 34 if is_fullscreen else 38
        base_left = 390 if left_safe_px is None else int(left_safe_px)
        base_right = 155 if right_safe_px is None else int(right_safe_px)
        eff_left = min(base_left, max(240, int(win_width * 0.44))) if win_width < 760 else base_left
        safe_left = win_left + eff_left
        safe_right = win_left + win_width - base_right

        window_center_x = int(round(win_left + (win_width - hud_w) / 2.0)) + dock_offset_x
        target_y = win_top + max(2, (titlebar_h - hud_h) // 2) + int(dock_offset_y)

        if safe_right - safe_left >= hud_w:
            if safe_left <= window_center_x <= safe_right - hud_w:
                target_x = window_center_x
            else:
                blank_center_x = int(round((safe_left + safe_right - hud_w) / 2.0)) + dock_offset_x
                target_x = max(safe_left, min(blank_center_x, safe_right - hud_w))
        else:
            target_x = max(win_left + 84, safe_right - hud_w)
        return target_x, target_y

    left_pad, right_pad = (220, 360)
    titlebar_h = 38
    safe_left = win_left + left_pad
    safe_right = win_left + win_width - right_pad
    window_center_x = int(round(win_left + (win_width - hud_w) / 2.0)) + dock_offset_x

    if safe_right - safe_left >= hud_w:
        target_x = max(safe_left, min(window_center_x, safe_right - hud_w))
        target_y = win_top + max(3, (titlebar_h - hud_h) // 2) + int(dock_offset_y)
    else:
        target_x = win_left + max(8, (win_width - hud_w) // 2)
        target_y = win_top + titlebar_h + int(dock_offset_y)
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

    def update_countdown(self, bucket: QuotaBucket, now_utc: datetime) -> None:
        """仅原地刷新重置倒计时文案，避免销毁重建卡片"""
        countdown = bucket.format_countdown_short(now_utc)
        reset_at = bucket.format_reset_local(now_utc)
        if countdown in ("未触发", "--"):
            self.reset_lbl.setText(f"状态: {reset_at}")
        else:
            self.reset_lbl.setText(f"重置: {countdown} 后（{reset_at}）")


def _build_dialog_stylesheet(palette: ThemePalette) -> str:
    """构建二级弹窗统一样式表（含焦点框、悬停态、按下态与右键菜单可读性）"""
    bg = "#12141A" if palette.is_dark else "#FCFDFF"
    fg = palette.text_primary
    bd = "rgba(255, 255, 255, 34)" if palette.is_dark else "rgba(15, 23, 42, 26)"
    focus_bd = "rgba(255, 255, 255, 110)" if palette.is_dark else "rgba(15, 23, 42, 110)"
    inp_bg = "rgba(255, 255, 255, 14)" if palette.is_dark else "rgba(15, 23, 42, 8)"
    pressed_bg = "rgba(255, 255, 255, 44)" if palette.is_dark else "rgba(15, 23, 42, 28)"
    return (
        f"QDialog {{ background: {bg}; color: {fg}; }}"
        f"QLabel {{ color: {fg}; font-size: 12px; }}"
        f"QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ "
        f"background: {inp_bg}; color: {fg}; border: 1px solid {bd}; "
        f"border-radius: 7px; padding: 6px 8px; font-size: 12px; }}"
        f"QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ "
        f"border: 1px solid {focus_bd}; }}"
        f"QPushButton {{ background: {palette.btn_bg}; color: {fg}; border: 1px solid {bd}; "
        f"border-radius: 7px; padding: 5px 11px; font-size: 11.5px; }}"
        f"QPushButton:hover {{ background: {palette.btn_hover}; }}"
        f"QPushButton:pressed {{ background: {pressed_bg}; }}"
        f"QPushButton:disabled {{ opacity: 0.45; }}"
        f"QPushButton#primaryBtn {{ background: {palette.btn_active_bg}; color: {palette.btn_active_text}; font-weight: 600; }}"
        f"QPushButton#primaryBtn:hover {{ background: {palette.btn_hover}; border: 1px solid {focus_bd}; }}"
        f"QPushButton#primaryBtn:pressed {{ background: {pressed_bg}; }}"
        + build_menu_stylesheet(palette)
    )


def _center_and_elevate_dialog(
    dlg: QDialog,
    parent_widget: Optional[QWidget],
    focus_widget: Optional[QWidget] = None,
) -> None:
    """将二级弹窗居中于父面板并置于顶层（兼容 Windows/macOS 全屏 Space 与输入焦点）"""
    dlg.adjustSize()
    scr = (
        (parent_widget.screen() if parent_widget is not None else None)
        or QGuiApplication.screenAt(dlg.geometry().center())
        or QGuiApplication.primaryScreen()
    )
    if parent_widget is not None and parent_widget.isVisible():
        pg = parent_widget.frameGeometry()
        tx = pg.center().x() - dlg.width() // 2
        ty = pg.center().y() - dlg.height() // 2
    elif scr is not None:
        area = scr.availableGeometry()
        tx = area.center().x() - dlg.width() // 2
        ty = area.center().y() - dlg.height() // 2
    else:
        tx, ty = dlg.x(), dlg.y()

    if scr is not None:
        area = scr.availableGeometry()
        tx = max(area.left() + 8, min(tx, area.right() - dlg.width() - 8))
        ty = max(area.top() + 8, min(ty, area.bottom() - dlg.height() - 8))
    dlg.move(tx, ty)
    configure_overlay_window(int(dlg.winId()), elevated=True)

    def _activate() -> None:
        if not dlg.isVisible():
            return
        configure_overlay_window(int(dlg.winId()), elevated=True)
        dlg.raise_()
        dlg.activateWindow()
        if focus_widget is not None:
            focus_widget.setFocus(Qt.FocusReason.PopupFocusReason)

    QTimer.singleShot(0, _activate)


class ClaudeConfigDialog(QDialog):
    """Claude 只读防呆配置弹窗（仅存本机，强制 ≥60 秒轮询，不注入官方客户端）"""

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Claude 只读凭据配置")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(440)
        self._parent_ref = parent
        self.cleared = False
        self.session_key = ""
        self.org_id = ""

        cur_key, cur_org = load_claude_credentials()

        sub = palette.text_secondary
        self.setStyleSheet(_build_dialog_stylesheet(palette))

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hint_lbl = QLabel(
            "只读防风控说明：仅调用官方只读 /usage 查询接口，最小间隔强制 60 秒；"
            "凭据仅加密/受限存放在本机应用目录，不会修改浏览器或桌面端。"
        )
        hint_lbl.setWordWrap(True)
        hint_lbl.setStyleSheet(f"color: {sub}; font-size: 11px;")
        root.addWidget(hint_lbl)

        form = QFormLayout()
        form.setSpacing(8)

        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self.key_edit = QLineEdit(cur_key)
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
        self.key_edit.setPlaceholderText("粘贴 Cookie 中的 sessionKey (sk-ant-sid...)")
        self.key_edit.setToolTip(
            "从浏览器开发者工具 Application/存储 → Cookies → claude.ai 中复制 sessionKey 的值；支持 Ctrl+V / Cmd+V 或右键粘贴"
        )
        self.toggle_btn = QPushButton("显示")
        self.toggle_btn.setFixedWidth(52)
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.setToolTip("显示或隐藏 sessionKey 明文")

        def _toggle_echo() -> None:
            is_pwd = self.key_edit.echoMode() == QLineEdit.EchoMode.Password
            self.key_edit.setEchoMode(QLineEdit.EchoMode.Normal if is_pwd else QLineEdit.EchoMode.Password)
            self.toggle_btn.setText("隐藏" if is_pwd else "显示")

        self.toggle_btn.clicked.connect(_toggle_echo)
        key_row.addWidget(self.key_edit)
        key_row.addWidget(self.toggle_btn)

        self.org_edit = QLineEdit(cur_org)
        self.org_edit.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
        self.org_edit.setPlaceholderText("选填，留空将自动探测 Organization UUID")
        self.org_edit.setToolTip(
            "通常可留空，保存后会自动探测；若多组织账号探测不准，可手动填入 claude.ai 的 Organization UUID"
        )

        form.addRow("sessionKey:", key_row)
        form.addRow("Org ID:", self.org_edit)
        root.addLayout(form)

        self.error_lbl = QLabel("")
        self.error_lbl.setWordWrap(True)
        self.error_lbl.setStyleSheet("color: #EF4444; font-size: 11px;")
        self.error_lbl.hide()
        root.addWidget(self.error_lbl)
        self.key_edit.textChanged.connect(lambda _t: self.error_lbl.hide())

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.clear_btn = QPushButton("清除凭据")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setToolTip("删除本机已保存的 Claude 只读凭据")
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.setToolTip("放弃修改并关闭窗口 (Esc)")
        self.save_btn = QPushButton("保存并刷新")
        self.save_btn.setObjectName("primaryBtn")
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.setDefault(True)
        self.save_btn.setToolTip("保存凭据到本机并立即异步刷新 Claude 算力")

        self.clear_btn.clicked.connect(self._on_clear)
        self.cancel_btn.clicked.connect(self.reject)
        self.save_btn.clicked.connect(self._on_save)

        btn_row.addWidget(self.clear_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.save_btn)
        root.addLayout(btn_row)

    def showEvent(self, event: object) -> None:
        super().showEvent(event)
        _center_and_elevate_dialog(self, self._parent_ref, focus_widget=self.key_edit)

    def _on_clear(self) -> None:
        self.cleared = True
        self.accept()

    def _on_save(self) -> None:
        self.session_key = self.key_edit.text().strip()
        self.org_id = self.org_edit.text().strip()
        if not self.session_key:
            self.error_lbl.setText("请先粘贴有效的 sessionKey，再点击保存并刷新。")
            self.error_lbl.show()
            self.adjustSize()
            self.key_edit.setFocus()
            return
        self.accept()


class ChatGPTCalibrateDialog(QDialog):
    """ChatGPT 混合估算参数与手动校准弹窗"""

    def __init__(
        self,
        palette: ThemePalette,
        cur_plan: str = "plus",
        cur_short_h: int = 3,
        cur_short_limit: int = 80,
        cur_weekly_limit: int = 400,
        cur_short_rem_pct: float = 100.0,
        cur_weekly_rem_pct: float = 100.0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("ChatGPT 手动校准")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(390)
        self._parent_ref = parent
        self.reset_requested = False
        self.result_payload: dict = {}

        sub = palette.text_secondary
        self.setStyleSheet(_build_dialog_stylesheet(palette))

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        tip = QLabel("官方不直接暴露 ChatGPT 精确百分比，可通过套餐模板或当前实际体感剩余百分比随时校准。")
        tip.setWordWrap(True)
        tip.setStyleSheet(f"color: {sub}; font-size: 11px;")
        root.addWidget(tip)

        form = QFormLayout()
        form.setSpacing(8)

        self.plan_combo = QComboBox()
        plan_keys = ["plus", "team", "pro", "custom"]
        for k in plan_keys:
            self.plan_combo.addItem(str(CHATGPT_PLANS[k]["label"]), k)
        if cur_plan in plan_keys:
            self.plan_combo.setCurrentIndex(plan_keys.index(cur_plan))

        self.short_h_spin = QSpinBox()
        self.short_h_spin.setRange(1, 24)
        self.short_h_spin.setValue(int(cur_short_h))

        self.short_limit_spin = QSpinBox()
        self.short_limit_spin.setRange(1, 5000)
        self.short_limit_spin.setValue(int(cur_short_limit))

        self.weekly_limit_spin = QSpinBox()
        self.weekly_limit_spin.setRange(1, 20000)
        self.weekly_limit_spin.setValue(int(cur_weekly_limit))

        self.short_rem_spin = QDoubleSpinBox()
        self.short_rem_spin.setRange(0.0, 100.0)
        self.short_rem_spin.setDecimals(1)
        self.short_rem_spin.setSuffix(" %")
        self.short_rem_spin.setValue(float(cur_short_rem_pct))

        self.weekly_rem_spin = QDoubleSpinBox()
        self.weekly_rem_spin.setRange(0.0, 100.0)
        self.weekly_rem_spin.setDecimals(1)
        self.weekly_rem_spin.setSuffix(" %")
        self.weekly_rem_spin.setValue(float(cur_weekly_rem_pct))

        self.reset_min_spin = QSpinBox()
        self.reset_min_spin.setRange(0, 7 * 1440)
        self.reset_min_spin.setSpecialValueText("保持自动推算")
        self.reset_min_spin.setSuffix(" 分钟后重置")
        self.reset_min_spin.setValue(0)

        def _on_plan_changed(idx: int) -> None:
            pk = self.plan_combo.itemData(idx)
            if pk in CHATGPT_PLANS and pk != "custom":
                preset = CHATGPT_PLANS[pk]
                self.short_h_spin.setValue(int(preset["short_window_hours"]))
                self.short_limit_spin.setValue(int(preset["short_limit"]))
                self.weekly_limit_spin.setValue(int(preset["weekly_limit"]))

        self.plan_combo.currentIndexChanged.connect(_on_plan_changed)

        form.addRow("订阅套餐:", self.plan_combo)
        form.addRow("短窗时长(小时):", self.short_h_spin)
        form.addRow("短窗参考上限:", self.short_limit_spin)
        form.addRow("每周参考上限:", self.weekly_limit_spin)
        form.addRow("短窗剩余校准:", self.short_rem_spin)
        form.addRow("每周剩余校准:", self.weekly_rem_spin)
        form.addRow("重置倒计时:", self.reset_min_spin)
        root.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.reset_btn = QPushButton("清空归零")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.setToolTip("清空本地估算记录并恢复 100% 满额")
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.setToolTip("放弃修改并关闭窗口 (Esc)")
        self.apply_btn = QPushButton("应用校准")
        self.apply_btn.setObjectName("primaryBtn")
        self.apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_btn.setDefault(True)
        self.apply_btn.setToolTip("按当前设定校准本地估算基线")

        self.reset_btn.clicked.connect(self._on_reset)
        self.cancel_btn.clicked.connect(self.reject)
        self.apply_btn.clicked.connect(self._on_apply)

        btn_row.addWidget(self.reset_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.apply_btn)
        root.addLayout(btn_row)

    def showEvent(self, event: object) -> None:
        super().showEvent(event)
        _center_and_elevate_dialog(self, self._parent_ref, focus_widget=self.plan_combo)

    def _on_reset(self) -> None:
        self.reset_requested = True
        self.accept()

    def _on_apply(self) -> None:
        reset_mins = self.reset_min_spin.value()
        self.result_payload = {
            "plan": str(self.plan_combo.currentData() or "plus"),
            "short_window_hours": self.short_h_spin.value(),
            "short_limit": self.short_limit_spin.value(),
            "weekly_limit": self.weekly_limit_spin.value(),
            "short_remaining_pct": self.short_rem_spin.value(),
            "weekly_remaining_pct": self.weekly_rem_spin.value(),
            "reset_in_minutes": reset_mins if reset_mins > 0 else None,
        }
        self.accept()


def _build_detail_container_stylesheet(palette: ThemePalette) -> str:
    """构建详情面板容器级统一样式表（含悬停态、按下态、禁用态与选中态，避免定时重设破坏点击热区）"""
    pressed_bg = "rgba(255, 255, 255, 48)" if palette.is_dark else "rgba(15, 23, 42, 32)"
    close_hover_bg = "rgba(239, 68, 68, 56)" if palette.is_dark else "rgba(220, 38, 38, 28)"
    close_hover_fg = "#FCA5A5" if palette.is_dark else "#B91C1C"
    close_hover_bd = "rgba(239, 68, 68, 130)" if palette.is_dark else "rgba(220, 38, 38, 95)"
    return (
        f"#detailContainer {{ background: {palette.panel_bg}; border: 1px solid {palette.panel_border}; border-radius: 13px; }}"
        f"#detailContainer QPushButton {{ background: {palette.btn_bg}; color: {palette.text_secondary}; "
        f"border: 1px solid {palette.card_border}; border-radius: 7px; font-size: 11px; padding: 2px 6px; }}"
        f"#detailContainer QPushButton:hover {{ background: {palette.btn_hover}; color: {palette.text_primary}; }}"
        f"#detailContainer QPushButton:pressed {{ background: {pressed_bg}; color: {palette.text_primary}; }}"
        f"#detailContainer QPushButton:disabled {{ opacity: 0.52; color: {palette.text_muted}; }}"
        f'#detailContainer QPushButton[active="true"] {{ background: {palette.btn_active_bg}; color: {palette.btn_active_text}; font-weight: 600; }}'
        f'#detailContainer QPushButton[active="true"]:hover {{ background: {palette.btn_hover}; color: {palette.text_primary}; }}'
        f'#detailContainer QPushButton[active="true"]:pressed {{ background: {pressed_bg}; color: {palette.text_primary}; }}'
        f"#detailContainer QPushButton#pinBtn {{ padding: 2px 8px; font-size: 11px; }}"
        f"#detailContainer QPushButton#closeBtn {{ padding: 0px; font-size: 12px; font-weight: 600; }}"
        f"#detailContainer QPushButton#closeBtn:hover {{ background: {close_hover_bg}; color: {close_hover_fg}; border: 1px solid {close_hover_bd}; }}"
        f"#detailContainer QPushButton#closeBtn:pressed {{ background: {close_hover_bd}; color: #FFFFFF; }}"
        f'#detailContainer QPushButton[grpPin="true"] {{ font-size: 10px; padding: 1px 7px; border-radius: 6px; color: {palette.text_muted}; }}'
        f'#detailContainer QPushButton[grpPin="true"][active="true"] {{ color: {palette.btn_active_text}; }}'
    )


class DetailPopup(QWidget):
    """Apple Popover 风格展开式多平台算力仪表盘"""

    refresh_clicked = Signal()
    toggle_dock_clicked = Signal()
    toggle_scope_clicked = Signal()
    cycle_theme_clicked = Signal()
    cycle_interval_clicked = Signal()
    toggle_autostart_clicked = Signal()
    toggle_pin_clicked = Signal()
    select_primary_group_clicked = Signal(str)
    select_platform_clicked = Signal(str)
    claude_config_saved = Signal(str, str)
    claude_config_cleared = Signal()
    chatgpt_record_clicked = Signal()
    chatgpt_rate_limit_clicked = Signal(int)
    chatgpt_calibrated = Signal(dict)
    chatgpt_reset_clicked = Signal()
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
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setFixedWidth(376)

        self._palette: Optional[ThemePalette] = None
        self._last_snapshot: Optional[QuotaSnapshot] = None
        self._last_config: Optional[HudConfig] = None
        self._active_platform: str = "antigravity"
        self._host_kind: str = "desktop"
        self._overlay_configured = False
        self._shown_at_ts = 0.0
        self._last_dismiss_ts = 0.0
        self._modal_open = False
        self._active_modal: Optional[QDialog] = None
        self._last_theme_sig: str = ""
        self._last_groups_sig: Optional[tuple] = None
        self._bucket_rows: list[tuple[BucketRowWidget, QuotaBucket]] = []
        self._all_static_btns: list[QPushButton] = []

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
        self.source_badge = QLabel("")
        self.sync_lbl = QLabel("同步中...")
        self.pin_btn = QPushButton("○ 固定")
        self.pin_btn.setObjectName("pinBtn")
        self.pin_btn.setToolTip("点击固定面板（失焦时不会自动收起）")
        self.pin_btn.setFixedHeight(24)
        self.pin_btn.setMinimumWidth(64)
        self.pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_btn.clicked.connect(self.toggle_pin_clicked.emit)

        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("closeBtn")
        self.close_btn.setToolTip("关闭面板 (Esc)")
        self.close_btn.setFixedSize(26, 26)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.close_clicked.emit)

        header.addWidget(self.header_title)
        header.addWidget(self.source_badge)
        header.addStretch(1)
        header.addWidget(self.sync_lbl)
        header.addWidget(self.pin_btn)
        header.addWidget(self.close_btn)
        layout.addLayout(header)

        # 平台快速切换栏（Antigravity / Claude / ChatGPT）
        platform_row = QHBoxLayout()
        platform_row.setSpacing(6)
        self._platform_btns: dict[str, QPushButton] = {}
        platform_tips = {
            "antigravity": "切换到 Antigravity 官方 CLI 算力视图",
            "claude": "切换到 Claude 网页/桌面端算力视图",
            "chatgpt": "切换到 ChatGPT 混合估算算力视图",
        }
        for pid, label in (("antigravity", "Antigravity"), ("claude", "Claude"), ("chatgpt", "ChatGPT")):
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(24)
            btn.setToolTip(platform_tips[pid])
            btn.clicked.connect(lambda _checked=False, p=pid: self.select_platform_clicked.emit(p))
            self._platform_btns[pid] = btn
            platform_row.addWidget(btn)
        layout.addLayout(platform_row)

        self.stale_banner = QLabel("")
        self.stale_banner.setWordWrap(True)
        self.stale_banner.hide()
        layout.addWidget(self.stale_banner)

        self.groups_layout = QVBoxLayout()
        self.groups_layout.setContentsMargins(0, 0, 0, 0)
        self.groups_layout.setSpacing(10)
        layout.addLayout(self.groups_layout)

        # 平台专属工具条（仅在 Claude / ChatGPT 时按需显露）
        self.provider_bar = QWidget(self.container)
        pb_layout = QHBoxLayout(self.provider_bar)
        pb_layout.setContentsMargins(0, 0, 0, 0)
        pb_layout.setSpacing(6)

        self.claude_cfg_btn = QPushButton("⚙ 只读凭据配置")
        self.claude_cfg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.claude_cfg_btn.setFixedHeight(26)
        self.claude_cfg_btn.setToolTip("配置或清除 Claude sessionKey 只读凭据（仅存本机）")
        self.claude_cfg_btn.clicked.connect(self._open_claude_dialog)
        self.claude_note_lbl = QLabel("≥60s 低频只读 · 防风控")

        self.gpt_plus1_btn = QPushButton("+1 对话")
        self.gpt_plus1_btn.setToolTip("手动记录 1 次 ChatGPT 对话消耗")
        self.gpt_limit_btn = QPushButton("标记限流")
        self.gpt_limit_btn.setToolTip("标记当前已触发 ChatGPT 限流（进入 3 小时冷却倒计时）")
        self.gpt_cal_btn = QPushButton("手动校准")
        self.gpt_cal_btn.setToolTip("打开 ChatGPT 套餐与当前剩余额度手动校准弹窗")
        for btn in (self.gpt_plus1_btn, self.gpt_limit_btn, self.gpt_cal_btn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(26)
        self.gpt_plus1_btn.clicked.connect(self.chatgpt_record_clicked.emit)
        self.gpt_limit_btn.clicked.connect(lambda: self.chatgpt_rate_limit_clicked.emit(180))
        self.gpt_cal_btn.clicked.connect(self._open_chatgpt_dialog)

        pb_layout.addWidget(self.claude_cfg_btn)
        pb_layout.addWidget(self.claude_note_lbl)
        pb_layout.addWidget(self.gpt_plus1_btn)
        pb_layout.addWidget(self.gpt_limit_btn)
        pb_layout.addWidget(self.gpt_cal_btn)
        self.provider_bar.hide()
        layout.addWidget(self.provider_bar)

        ctrl_row1 = QHBoxLayout()
        ctrl_row1.setSpacing(6)
        self.dock_btn = QPushButton("◎ 居中磁吸")
        self.dock_btn.setToolTip("切换「居中磁吸宿主顶栏」与「自由悬浮」模式")
        self.scope_btn = QPushButton("◈ 跟随全部 AI")
        self.scope_btn.setToolTip("切换跟随范围：跟随全部 AI / 仅随反重力 / 常驻显示")
        self.refresh_btn = QPushButton("↻ 立即刷新")
        self.refresh_btn.setObjectName("refreshBtn")
        self.refresh_btn.setToolTip("立即刷新当前平台算力配额")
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
        self.theme_btn = QPushButton("◑ 自动(随软件)")
        self.theme_btn.setToolTip("切换外观主题：自动(随软件) / 深色 / 浅色")
        self.interval_btn = QPushButton("◷ 60秒")
        self.interval_btn.setToolTip("切换后台自动刷新间隔：30秒 / 60秒 / 120秒")
        self.autostart_btn = QPushButton("↗ 自启: 关")
        self.autostart_btn.setToolTip("开启或关闭开机自动启动")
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

        self._all_static_btns = [
            self.pin_btn,
            self.close_btn,
            *self._platform_btns.values(),
            self.claude_cfg_btn,
            self.gpt_plus1_btn,
            self.gpt_limit_btn,
            self.gpt_cal_btn,
            self.dock_btn,
            self.scope_btn,
            self.refresh_btn,
            self.theme_btn,
            self.interval_btn,
            self.autostart_btn,
        ]

        # 显式注册 WindowShortcut，确保焦点在子按钮上时按 Esc 也能可靠关闭面板
        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._esc_shortcut.activated.connect(self._on_escape_shortcut)

    def is_modal_open(self) -> bool:
        return bool(self._modal_open or self._active_modal is not None)

    def is_recently_shown(self, grace_sec: float = 0.35) -> bool:
        return self.isVisible() and (time.monotonic() - self._shown_at_ts) <= grace_sec

    def _restore_focus_after_modal(self) -> None:
        if self.isVisible() and not self.is_modal_open():
            self.raise_()
            self.activateWindow()

    @property
    def last_dismiss_ts(self) -> float:
        return self._last_dismiss_ts

    def has_pressed_button(self) -> bool:
        return any(btn.isDown() for btn in self._all_static_btns)

    def _set_btn_active(self, btn: QPushButton, active: bool) -> None:
        cur = bool(btn.property("active"))
        if cur == bool(active):
            return
        btn.setProperty("active", bool(active))
        if not btn.isDown():
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _on_escape_shortcut(self) -> None:
        if self.is_modal_open():
            return
        self._last_dismiss_ts = time.monotonic()
        self.dismiss_requested.emit()

    def _open_claude_dialog(self) -> None:
        if not self._palette:
            return
        if self._active_modal is not None:
            self._active_modal.raise_()
            self._active_modal.activateWindow()
            return
        self._modal_open = True
        dlg = ClaudeConfigDialog(self._palette, self)
        self._active_modal = dlg
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                if dlg.cleared:
                    self.claude_config_cleared.emit()
                elif dlg.session_key:
                    self.claude_config_saved.emit(dlg.session_key, dlg.org_id)
        finally:
            self._active_modal = None
            self._modal_open = False
            self._shown_at_ts = time.monotonic()
            if self.isVisible():
                self.raise_()
                self.activateWindow()
                QTimer.singleShot(0, self._restore_focus_after_modal)

    def _open_chatgpt_dialog(self) -> None:
        if not self._palette:
            return
        if self._active_modal is not None:
            self._active_modal.raise_()
            self._active_modal.activateWindow()
            return
        from .providers.chatgpt import ChatGPTState

        st = ChatGPTState.load()
        cur_s_rem = 100.0
        cur_w_rem = 100.0
        if self._last_snapshot and self._last_snapshot.ok and self._last_snapshot.groups:
            g = self._last_snapshot.groups[0]
            b5 = g.get_bucket("5h")
            bw = g.get_bucket("weekly")
            if b5:
                cur_s_rem = b5.remaining_pct
            if bw:
                cur_w_rem = bw.remaining_pct

        self._modal_open = True
        dlg = ChatGPTCalibrateDialog(
            self._palette,
            cur_plan=st.plan,
            cur_short_h=st.short_window_hours,
            cur_short_limit=st.short_limit,
            cur_weekly_limit=st.weekly_limit,
            cur_short_rem_pct=cur_s_rem,
            cur_weekly_rem_pct=cur_w_rem,
            parent=self,
        )
        self._active_modal = dlg
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                if dlg.reset_requested:
                    self.chatgpt_reset_clicked.emit()
                elif dlg.result_payload:
                    self.chatgpt_calibrated.emit(dlg.result_payload)
        finally:
            self._active_modal = None
            self._modal_open = False
            self._shown_at_ts = time.monotonic()
            if self.isVisible():
                self.raise_()
                self.activateWindow()
                QTimer.singleShot(0, self._restore_focus_after_modal)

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
        configure_overlay_window(int(self.winId()), elevated=False, non_activating=True)

    def hideEvent(self, event: object) -> None:
        self._fade_anim.stop()
        self.setWindowOpacity(1.0)
        super().hideEvent(event)

    def keyPressEvent(self, event: object) -> None:
        if event.key() == Qt.Key.Key_Escape:
            if not self.is_modal_open():
                self._last_dismiss_ts = time.monotonic()
                self.dismiss_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event: object) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange:
            if (
                not self.is_modal_open()
                and not self.isActiveWindow()
                and self.isVisible()
                and self._last_config is not None
                and not self._last_config.detail_pinned
                and (time.monotonic() - self._shown_at_ts) > 0.24
            ):
                self._last_dismiss_ts = time.monotonic()
                self.dismiss_requested.emit()

    def _clear_groups(self) -> None:
        self._bucket_rows.clear()
        while self.groups_layout.count():
            item = self.groups_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    @staticmethod
    def _build_groups_signature(
        snapshot: Optional[QuotaSnapshot],
        primary_kw: str,
        platform_id: str,
        theme_sig: str,
    ) -> tuple:
        if snapshot is None:
            return ("loading", platform_id, theme_sig)
        if not snapshot.ok:
            return ("err", platform_id, snapshot.needs_config, snapshot.error, snapshot.hint, theme_sig)
        grp_sigs = []
        for g in snapshot.groups:
            b_sigs = tuple(
                (b.id, b.window, b.remaining_pct, b.used_pct, b.delta_session, b.reset_time_utc)
                for b in g.buckets
            )
            grp_sigs.append((g.name, g.keyword, g.description, b_sigs))
        return ("ok", platform_id, primary_kw, theme_sig, tuple(grp_sigs))

    def render(
        self,
        snapshot: Optional[QuotaSnapshot],
        config: HudConfig,
        palette: ThemePalette,
        refreshing: bool = False,
        platform_id: str = "antigravity",
        host_kind: str = "desktop",
    ) -> None:
        self._palette = palette
        self._last_snapshot = snapshot
        self._last_config = config
        self._active_platform = (platform_id or "antigravity").strip().lower()
        self._host_kind = (host_kind or "desktop").strip().lower()
        now_utc = datetime.now(timezone.utc)

        pname = PLATFORM_DISPLAY_NAMES.get(self._active_platform, "AI")
        self.header_title.setText(f"{pname} 算力详情")

        if refreshing:
            self.sync_lbl.setText("正在同步...")
        elif snapshot and snapshot.ok and snapshot.stale:
            self.sync_lbl.setText(f"缓存 {snapshot.fetched_at.astimezone().strftime('%H:%M')}")
        elif snapshot and snapshot.ok:
            self.sync_lbl.setText(f"更新 {snapshot.fetched_at.astimezone().strftime('%H:%M:%S')}")
        elif snapshot and snapshot.needs_config:
            self.sync_lbl.setText("待配置")
        else:
            self.sync_lbl.setText("连接异常")

        # 模态弹窗开启或用户正在按下按钮时，不修改样式表也不销毁重建任何子控件
        if self.is_modal_open() or self.has_pressed_button():
            return

        theme_sig = f"{palette.name}:{palette.panel_bg}:{palette.text_primary}"
        theme_changed = theme_sig != self._last_theme_sig
        if theme_changed:
            self._last_theme_sig = theme_sig
            self._shadow_fx.setColor(QColor(0, 0, 0, 145 if palette.is_dark else 58))
            self.container.setStyleSheet(_build_detail_container_stylesheet(palette))
            self.header_title.setStyleSheet(
                f"color: {palette.text_primary}; font-size: 13px; font-weight: 700; background: transparent;"
            )
            self.sync_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 11px; background: transparent;")
            self.claude_note_lbl.setStyleSheet(
                f"color: {palette.text_muted}; font-size: 10.5px; background: transparent;"
            )

        badge_parts: list[str] = []
        if self._host_kind == "brave" and self._active_platform != "antigravity":
            badge_parts.append("Brave")
        elif self._active_platform != "antigravity":
            badge_parts.append("桌面")
        if snapshot and snapshot.is_estimated:
            badge_parts.append("估算")
        if badge_parts:
            self.source_badge.setText(" · ".join(badge_parts))
            if theme_changed or not self.source_badge.isVisible():
                self.source_badge.setStyleSheet(
                    f"background: {palette.btn_bg}; color: {palette.text_secondary}; "
                    f"border: 1px solid {palette.card_border}; border-radius: 5px; font-size: 10px; padding: 1px 5px;"
                )
            self.source_badge.show()
        else:
            self.source_badge.hide()

        banner_text = ""
        if snapshot and snapshot.ok and snapshot.stale:
            hhmm = snapshot.fetched_at.astimezone().strftime("%H:%M")
            banner_text = f"网络波动 · 当前展示 {hhmm} 缓存数据（可点下方立即刷新重试）"
        elif (
            sys.platform == "darwin"
            and config.follow_mode == FOLLOW_ALL_AI
            and not has_screen_recording_permission()
        ):
            banner_text = "macOS 提示：如需自动识别 Brave 网页标签，请在「系统设置 → 屏幕录制」授权本应用"

        if banner_text:
            self.stale_banner.setText(banner_text)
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

        for pid, pbtn in self._platform_btns.items():
            self._set_btn_active(pbtn, pid == self._active_platform)

        if self._active_platform == "claude":
            self.provider_bar.show()
            self.claude_cfg_btn.show()
            self.claude_note_lbl.show()
            self._set_btn_active(self.claude_cfg_btn, bool(snapshot and snapshot.needs_config))
            self.gpt_plus1_btn.hide()
            self.gpt_limit_btn.hide()
            self.gpt_cal_btn.hide()
        elif self._active_platform == "chatgpt":
            self.provider_bar.show()
            self.claude_cfg_btn.hide()
            self.claude_note_lbl.hide()
            for btn in (self.gpt_plus1_btn, self.gpt_limit_btn, self.gpt_cal_btn):
                btn.show()
                self._set_btn_active(btn, False)
        else:
            self.provider_bar.hide()

        self.pin_btn.setText("◉ 已固定" if config.detail_pinned else "○ 固定")
        self.pin_btn.setToolTip(
            "已固定面板（点击取消固定，失焦时将自动收起）"
            if config.detail_pinned
            else "点击固定面板（失焦时不会自动收起）"
        )
        self._set_btn_active(self.pin_btn, config.detail_pinned)
        self._set_btn_active(self.close_btn, False)

        self.dock_btn.setText("◎ 居中磁吸" if config.dock_mode == "dock" else "◇ 自由悬浮")
        self._set_btn_active(self.dock_btn, config.dock_mode == "dock")
        self.scope_btn.setText(FOLLOW_MODE_LABELS.get(config.follow_mode, "◈ 跟随全部 AI"))
        self._set_btn_active(self.scope_btn, config.follow_mode != FOLLOW_ALWAYS)

        self.refresh_btn.setEnabled(not refreshing)
        self.refresh_btn.setText("↻ 刷新中..." if refreshing else "↻ 立即刷新")
        self._set_btn_active(self.refresh_btn, False)

        theme_names = {"auto": "自动(随软件)", "dark": "深色", "light": "浅色"}
        self.theme_btn.setText(f"◑ {theme_names.get(config.theme, '自动')}")
        self._set_btn_active(self.theme_btn, config.theme == "auto")
        self.interval_btn.setText(f"◷ {config.refresh_seconds}秒")
        self._set_btn_active(self.interval_btn, False)
        self.autostart_btn.setText("↗ 自启: 开" if config.autostart else "↗ 自启: 关")
        self._set_btn_active(self.autostart_btn, config.autostart)

        primary_kw = config.get_primary_group(self._active_platform)
        groups_sig = self._build_groups_signature(snapshot, primary_kw, self._active_platform, theme_sig)
        if groups_sig == self._last_groups_sig:
            for row_widget, bucket_obj in self._bucket_rows:
                row_widget.update_countdown(bucket_obj, now_utc)
            return

        self._last_groups_sig = groups_sig
        self._clear_groups()
        if not snapshot:
            lbl = QLabel(f"正在读取 {pname} 算力数据...")
            lbl.setStyleSheet(f"color: {palette.text_secondary}; font-size: 12px; padding: 8px; background: transparent;")
            self.groups_layout.addWidget(lbl)
        elif not snapshot.ok:
            msg = snapshot.error
            if snapshot.hint:
                msg = f"{msg}\n{snapshot.hint}"
            lbl = QLabel(msg if snapshot.needs_config else f"读取异常：{msg}")
            lbl.setWordWrap(True)
            color = palette.text_secondary if snapshot.needs_config else "#EF4444"
            lbl.setStyleSheet(f"color: {color}; font-size: 12px; padding: 8px; background: transparent;")
            self.groups_layout.addWidget(lbl)
        else:
            primary_grp = snapshot.find_primary_group(primary_kw)
            for g in snapshot.groups:
                grp_box = QWidget(self.container)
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
                pin_grp_btn.setProperty("grpPin", True)
                pin_grp_btn.setProperty("active", bool(is_primary))
                pin_grp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                pin_grp_btn.setFixedHeight(22)
                pin_grp_btn.setToolTip(
                    "当前已在顶部胶囊主显该模型分组"
                    if is_primary
                    else "将该模型分组设为顶部胶囊主显"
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
                    self._bucket_rows.append((row, b))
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
    """纯矢量自绘 Apple 灵动岛风格微雕双生光纤胶囊（基准 236x28，全窗自动微放大，多目标居中磁吸）"""

    request_refresh = Signal()
    request_manual_refresh = Signal()
    request_quit = Signal()
    target_window_changed = Signal(int)
    window_motion_detected = Signal()
    platform_changed = Signal(str)
    interval_changed = Signal(int)
    claude_config_updated = Signal(str, str)
    claude_config_cleared = Signal()
    chatgpt_record_clicked = Signal()
    chatgpt_rate_limit_clicked = Signal(int)
    chatgpt_calibrated = Signal(dict)
    chatgpt_reset_clicked = Signal()

    def __init__(self, config: HudConfig) -> None:
        super().__init__()
        self.config = config
        self._sample_filter = ThemeSampleFilter(confirm_frames=2)
        self._sampled_hex: Optional[str] = None
        self.palette = resolve_palette(config.theme, self._sampled_hex)
        self.snapshot: Optional[QuotaSnapshot] = None
        self._snapshots: dict[str, QuotaSnapshot] = {}
        self.active_platform: str = "antigravity"
        self.active_host_kind: str = "desktop"
        self._manual_view_platform: Optional[str] = None
        self.refreshing = False
        self._manual_refreshing = False
        self._own_pid = os.getpid()

        self._hovered = False
        self._dragging = False
        self._detail_was_visible_on_press = False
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
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(HUD_MIN_WIDTH, HUD_HEIGHT)
        self.setMaximumSize(HUD_MAX_WIDTH + 8, HUD_MAX_HEIGHT + 4)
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
        self.detail.select_platform_clicked.connect(self.select_view_platform)
        self.detail.claude_config_saved.connect(self.claude_config_updated.emit)
        self.detail.claude_config_cleared.connect(self.claude_config_cleared.emit)
        self.detail.chatgpt_record_clicked.connect(self.chatgpt_record_clicked.emit)
        self.detail.chatgpt_rate_limit_clicked.connect(self.chatgpt_rate_limit_clicked.emit)
        self.detail.chatgpt_calibrated.connect(self.chatgpt_calibrated.emit)
        self.detail.chatgpt_reset_clicked.connect(self.chatgpt_reset_clicked.emit)
        self.detail.dismiss_requested.connect(self.dismiss_detail)
        self.detail.close_clicked.connect(self.hide_detail)

    def showEvent(self, event: object) -> None:
        super().showEvent(event)
        if not self._overlay_configured:
            self._overlay_configured = True
        configure_overlay_window(int(self.winId()), elevated=False, non_activating=True)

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
                max(HUD_MIN_WIDTH, int(round(val.width()))),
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

    def current_view_platform(self) -> str:
        if self._manual_view_platform:
            return self._manual_view_platform
        return self.active_platform or "antigravity"

    def _sync_palette(self) -> bool:
        new_pal = resolve_palette(
            self.config.theme,
            self._sampled_hex,
            allow_host_file=(self.active_platform == "antigravity"),
        )
        same_polarity = new_pal.is_dark == self.palette.is_dark
        color_diff = hex_color_distance(new_pal.pill_bg_hex, self.palette.pill_bg_hex)
        if same_polarity and color_diff < 16.0:
            return False
        self.palette = new_pal
        sig = f"theme={new_pal.name}(host={new_pal.host_surface_hex},pill={new_pal.pill_bg_hex})"
        if sig != self._last_theme_log:
            self._last_theme_log = sig
            logger.info("Theme synchronized: %s", sig)
        return True

    def _render_detail(self) -> None:
        view_pid = self.current_view_platform()
        view_snap = self._snapshots.get(view_pid) or (
            self.snapshot if (self.snapshot and self.snapshot.platform_id == view_pid) else None
        )
        host_kind = self.active_host_kind if view_pid == self.active_platform else "desktop"
        self.detail.render(
            view_snap,
            self.config,
            self.palette,
            refreshing=self.refreshing,
            platform_id=view_pid,
            host_kind=host_kind,
        )

    def _apply_active_snapshot_to_gauges(self) -> None:
        view_pid = self.current_view_platform()
        snap = self._snapshots.get(view_pid)
        self.snapshot = snap
        if snap and snap.ok:
            primary = snap.find_primary_group(self.config.get_primary_group(view_pid))
            b5 = primary.get_bucket("5h") if primary else None
            bw = primary.get_bucket("weekly") if primary else None
            self._animate_gauges(
                b5.remaining_pct if b5 else 0.0,
                bw.remaining_pct if bw else 0.0,
            )
        else:
            self._animate_gauges(0.0, 0.0)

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
            self._render_detail()

    def select_view_platform(self, platform_id: str) -> None:
        pid = (platform_id or "antigravity").strip().lower()
        self._manual_view_platform = None if pid == self.active_platform else pid
        self._apply_active_snapshot_to_gauges()
        self.platform_changed.emit(pid)
        self.render_now()

    def select_primary_group(self, keyword: str) -> None:
        view_pid = self.current_view_platform()
        kw = (keyword or self.config.get_primary_group(view_pid)).strip().lower()
        if kw == self.config.get_primary_group(view_pid):
            return
        self.config.set_primary_group(view_pid, kw)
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

    def update_snapshot(self, snapshot: QuotaSnapshot, platform_id: Optional[str] = None) -> None:
        pid = (platform_id or getattr(snapshot, "platform_id", "") or "antigravity").strip().lower()
        self._snapshots[pid] = snapshot
        if pid == self.current_view_platform():
            self.snapshot = snapshot
            if snapshot.ok:
                primary = snapshot.find_primary_group(self.config.get_primary_group(pid))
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
        if self.detail.isVisible() and not self.detail.is_modal_open():
            old_size = self.detail.size()
            self._render_detail()
            if self.detail.size() != old_size:
                self._position_detail()

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        w = float(max(HUD_MIN_WIDTH, self.width()))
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
        view_pid = self.current_view_platform()
        snap = self.snapshot
        layout = compute_twin_track_layout(w, h)
        pad_x = layout["pad_x"]
        gauge_w = layout["gauge_w"]

        # 确定第一层信息：左侧高信噪比三段式 + 右侧悬停轻显
        dot_color = QColor("#9CA3AF")
        prefix_text = ""
        value_text = (
            "同步官方算力中..."
            if view_pid == "antigravity"
            else f"同步 {PLATFORM_DISPLAY_NAMES.get(view_pid, '')} 中..."
        )
        suffix_text = ""
        right_text = ""
        right_color = QColor(p.text_secondary)
        pct_5h = self._disp_5h
        pct_wk = self._disp_wk

        if snap and not snap.ok:
            if snap.needs_config:
                dot_color = QColor("#8A93A2")
                value_text = f"{PLATFORM_DISPLAY_NAMES.get(view_pid, 'AI')} · 待配置"
                right_text = "⚙"
            else:
                dot_color = QColor("#EF4444")
                value_text = "波动 · 点此"
                right_text = "↻"
            pct_5h = 0.0
            pct_wk = 0.0
        elif snap and snap.ok:
            primary = snap.find_primary_group(self.config.get_primary_group(view_pid))
            b5 = primary.get_bucket("5h") if primary else None
            bw = primary.get_bucket("weekly") if primary else None

            if view_pid == "claude":
                grp_tag = "CL "
            elif view_pid == "chatgpt":
                grp_tag = "GPT "
            else:
                grp_tag = ""
                if primary and primary.keyword != "gemini":
                    grp_tag = "C/G " if "claude" in primary.short_name.lower() else f"{primary.short_name[:4]} "

            main_bucket = b5 or bw
            if main_bucket:
                dot_hex = status_dot_color(
                    main_bucket.remaining_pct,
                    is_dark=p.is_dark,
                    stale_warn=(snap.stale and snap.consecutive_failures >= 3),
                )
                dot_color = QColor(dot_hex)
                cd_main = main_bucket.format_countdown_short(now_utc)
                win_tag = "5H " if main_bucket is b5 else "WK "
                if view_pid == "chatgpt" and main_bucket is b5:
                    win_tag = ""
                prefix_text = f"{grp_tag}{win_tag}"
                value_text = f"{main_bucket.remaining_pct:.1f}%"
                suffix_text = f" · {cd_main}"

                d_txt, d_kind = _format_delta_badge(main_bucket.delta_session)
                if self._hovered and d_txt:
                    right_text = f"本次 {d_txt}"
                    right_color = QColor(p.delta_down if d_kind == "down" else p.delta_up)
                elif self._hovered and snap.stale:
                    right_text = "缓存"
                    right_color = QColor("#F0BE5E" if p.is_dark else "#B45309")
                elif self._hovered and snap.is_estimated:
                    right_text = "估算"
                    right_color = QColor(p.text_muted)
                elif bw and main_bucket is b5:
                    right_text = f"周 {bw.remaining_pct:.1f}%"
                    if bw.remaining_pct <= 20.0:
                        _, _, wk_accent = weekly_gauge_colors(bw.remaining_pct, is_dark=p.is_dark)
                        right_color = QColor(wk_accent)
                elif d_txt:
                    right_text = d_txt
                    right_color = QColor(p.delta_down if d_kind == "down" else p.delta_up)
            else:
                value_text = f"{grp_tag}暂无数据"

        # 排版几何参数（22px 轻薄标题栏精简比例）
        top_row_y = round(0.8 * scale_h, 2)
        top_row_h = round(13.5 * scale_h, 2)
        dot_d = round(4.6 * (0.65 + 0.35 * scale_h), 2)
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

        base_pt = round(8.0 * (0.45 + 0.55 * scale_h), 2)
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
        if self._dragging or self.detail.is_modal_open():
            return

        now_ts = time.monotonic()
        need_sample_color = (
            self.config.theme == "auto"
            and not fast
            and not self._host_movesize_active
            and not self.detail.isVisible()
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
            win, fg_is_self = inspect_target_window_fast(
                self._tracked_hwnd,
                self._own_pid,
                exclude_phys_rect=excl,
                sample_color=False,
                check_occlusion=(not self._host_movesize_active),
                follow_mode=self.config.follow_mode,
                brave_keywords=self.config.brave_title_keywords,
            )
        if win is None:
            win, fg_is_self = find_target_window(
                self._own_pid,
                exclude_phys_rect=excl,
                sample_color=need_sample_color,
                preferred_hwnd=self._tracked_hwnd,
                follow_mode=self.config.follow_mode,
                brave_keywords=self.config.brave_title_keywords,
            )

        new_hwnd = win.hwnd if win else 0
        hwnd_changed = new_hwnd != self._tracked_hwnd
        if hwnd_changed:
            self._tracked_hwnd = new_hwnd
            self.target_window_changed.emit(new_hwnd)

        if win is not None:
            plat_changed = win.platform_id != self.active_platform
            host_changed = win.host_kind != self.active_host_kind
            if plat_changed or host_changed:
                self.active_platform = win.platform_id
                self.active_host_kind = win.host_kind
                if plat_changed:
                    self._manual_view_platform = None
                    self._sample_filter = ThemeSampleFilter(confirm_frames=2)
                    self._sampled_hex = None
                    self._apply_active_snapshot_to_gauges()
                    self.platform_changed.emit(win.platform_id)
                if self.detail.isVisible():
                    self._render_detail()
            elif hwnd_changed:
                self._sample_filter = ThemeSampleFilter(confirm_frames=2)
                self._sampled_hex = None

        # 防闪白主题采样滤波
        if win and win.sampled_bg_hex:
            self._sampled_hex = self._sample_filter.feed(win.sampled_bg_hex)
        if self._sync_palette():
            self.update()
            if self.detail.isVisible():
                self._render_detail()

        detail_active = self.detail.isVisible() and (
            self.detail.isActiveWindow()
            or self.detail.is_modal_open()
            or self.detail.is_recently_shown(0.35)
        )
        if not should_show_hud_for_window(win, self.config.follow_mode, fg_is_self, detail_active):
            if self.isVisible():
                self.hide()
            if self.detail.isVisible() and not self.detail.is_modal_open():
                self.detail.hide()
            return

        was_hidden = not self.isVisible()
        if was_hidden:
            self.show()
            configure_overlay_window(int(self.winId()), elevated=False, non_activating=True)
            order_overlay_front_no_activate(int(self.winId()))
        elif hwnd_changed or (win is not None and win.is_foreground and not self.detail.isVisible()):
            order_overlay_front_no_activate(int(self.winId()))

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
                left_safe_px=self.config.mac_left_safe_px,
                right_safe_px=self.config.mac_right_safe_px,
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
                dock_offset_y=self.config.dock_offset_y,
                left_safe_px=self.config.mac_left_safe_px,
                right_safe_px=self.config.mac_right_safe_px,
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
        target = self._compute_detail_pos()
        if self.detail.pos() != target:
            self.detail.move(target)

    def toggle_detail(self) -> None:
        if self.detail.isVisible():
            self.hide_detail()
        else:
            self._render_detail()
            pos = self._compute_detail_pos()
            self.detail.show_animated(pos)

    def dismiss_detail(self) -> None:
        """失焦或 Esc 自动收起：隐藏面板但保留用户的 detail_pinned 配置"""
        self.detail.hide()

    def hide_detail(self) -> None:
        """点击面板关闭按钮：停止动画、隐藏面板并解除固定"""
        self.detail._fade_anim.stop()
        self.detail.setWindowOpacity(1.0)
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
            self._render_detail()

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
            self._render_detail()

    def toggle_scope(self) -> None:
        self.config.cycle_follow_mode()
        self.config.save()
        self.update_dock_position()
        if self.detail.isVisible():
            self._render_detail()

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
        self.interval_changed.emit(self.config.refresh_seconds)
        if self.detail.isVisible():
            self._render_detail()

    def toggle_autostart(self) -> None:
        target = not self.config.autostart
        if set_autostart(target):
            self.config.autostart = target
            self.config.save()
        if self.detail.isVisible():
            self._render_detail()

    def toggle_pin(self) -> None:
        self.config.detail_pinned = not self.config.detail_pinned
        self.config.save()
        if self.detail.isVisible():
            self._render_detail()

    def hideEvent(self, event: object) -> None:
        self._dragging = False
        self._moved_during_drag = False
        self._magnet_pull = 0.0
        self._drag_will_snap = False
        self._hovered = False
        super().hideEvent(event)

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
            self._detail_was_visible_on_press = self.detail.isVisible()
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
                    self._render_detail()
            else:
                just_dismissed = (time.monotonic() - self.detail.last_dismiss_ts) < 0.25
                if self._detail_was_visible_on_press or just_dismissed:
                    self.hide_detail()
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
            "✓ 居中磁吸宿主顶栏" if self.config.dock_mode == "dock" else "◎ 居中磁吸回窗口顶栏",
            self,
        )
        act_snap.triggered.connect(self.snap_to_dock)
        menu.addAction(act_snap)

        mode_txt = FOLLOW_MODE_LABELS.get(self.config.follow_mode, "◈ 跟随全部 AI")
        act_scope = QAction(f"切换跟随模式（当前: {mode_txt}）", self)
        act_scope.triggered.connect(self.toggle_scope)
        menu.addAction(act_scope)

        theme_names = {"auto": "自动跟随窗口", "dark": "固定深色", "light": "固定浅色"}
        act_theme = QAction(f"◑ 主题: {theme_names.get(self.config.theme, '自动跟随窗口')}", self)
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
