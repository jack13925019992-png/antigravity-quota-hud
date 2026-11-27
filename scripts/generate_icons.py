"""跨平台生成 Apple Titanium Monochrome 多分辨率立体图标（Windows 多尺寸 .ico / macOS .icns / PNG）"""
from __future__ import annotations

import math
import os
import struct
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)


def _draw_arc_with_cap(
    painter: QPainter,
    cx: float,
    cy: float,
    radius: float,
    stroke_w: float,
    start_deg_cw_from_top: float,
    sweep_deg_cw: float,
    c_start: str,
    c_end: str,
    tip_glow: bool = True,
) -> None:
    """从正上方顺时针绘制圆头渐变光弧"""
    rect = QRectF(cx - radius, cy - radius, radius * 2.0, radius * 2.0)

    # 环形渐变：QConicalGradient 从 angle 起逆时针增加
    # 起点(angle)设为 c_start，顺时针转过 sweep 到达终点(angle - sweep)设为 c_end 亮部
    frac = max(0.05, min(0.95, sweep_deg_cw / 360.0))
    grad = QConicalGradient(QPointF(cx, cy), 90.0 - start_deg_cw_from_top)
    grad.setColorAt(0.0, QColor(c_start))
    grad.setColorAt(max(0.02, 1.0 - frac), QColor(c_end))
    grad.setColorAt(min(0.99, 1.0 - frac * 0.5), QColor(c_start))
    grad.setColorAt(1.0, QColor(c_start))

    pen = QPen(grad, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    qt_start = int(round((90.0 - start_deg_cw_from_top) * 16.0))
    qt_span = int(round(-sweep_deg_cw * 16.0))
    painter.drawArc(rect, qt_start, qt_span)

    if tip_glow:
        end_rad = math.radians(start_deg_cw_from_top + sweep_deg_cw - 90.0)
        ex = cx + radius * math.cos(end_rad)
        ey = cy + radius * math.sin(end_rad)
        halo_r = stroke_w * 0.95
        rg = QRadialGradient(ex, ey, halo_r)
        rg.setColorAt(0.0, QColor(255, 255, 255, 130))
        rg.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(rg)
        painter.drawEllipse(QPointF(ex, ey), halo_r, halo_r)


def render_app_icon_pixmap(size: int = 512) -> QPixmap:
    """绘制 Apple macOS Sequoia 黑曜石钛银立体微雕图标（按尺寸自适应细节）"""
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    s = float(size)
    is_tiny = size <= 24
    margin = s * (0.04 if is_tiny else 0.062)
    box = s - margin * 2.0
    corner = box * 0.225
    base_rect = QRectF(margin, margin, box, box)

    # 1) 柔和羽化外晕微影（仅中大尺寸绘制，避免硬黑边）
    if size >= 64:
        for step, alpha in ((0.014, 24), (0.007, 36)):
            shadow_rect = base_rect.adjusted(-s * step * 0.3, s * step * 0.5, s * step * 0.3, s * step * 1.1)
            shadow_path = QPainterPath()
            shadow_path.addRoundedRect(shadow_rect, corner, corner)
            painter.fillPath(shadow_path, QColor(0, 0, 0, alpha))

    # 2) 黑曜石立体底座（深邃纵向微渐变）
    base_path = QPainterPath()
    base_path.addRoundedRect(base_rect, corner, corner)
    bg_grad = QLinearGradient(0.0, margin, 0.0, margin + box)
    bg_grad.setColorAt(0.0, QColor("#252830"))
    bg_grad.setColorAt(0.45, QColor("#121419"))
    bg_grad.setColorAt(1.0, QColor("#07080B"))
    painter.fillPath(base_path, bg_grad)

    # 3) 内侧 CNC 金属高光倒角框
    bevel_inset = max(0.75, s * 0.005)
    bevel_rect = base_rect.adjusted(bevel_inset, bevel_inset, -bevel_inset, -bevel_inset)
    bevel_grad = QLinearGradient(0.0, bevel_rect.top(), 0.0, bevel_rect.bottom())
    bevel_grad.setColorAt(0.0, QColor(255, 255, 255, 78))
    bevel_grad.setColorAt(0.35, QColor(255, 255, 255, 26))
    bevel_grad.setColorAt(1.0, QColor(255, 255, 255, 14))
    painter.setPen(QPen(bevel_grad, max(1.0, s * 0.007)))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(bevel_rect, corner - bevel_inset, corner - bevel_inset)

    # 4) 中心微弱金属顶光漫反射（增强黑曜石曲面质感）
    if size >= 32:
        sheen = QRadialGradient(s * 0.5, s * 0.24, box * 0.58)
        sheen.setColorAt(0.0, QColor(255, 255, 255, 24))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.save()
        painter.setClipPath(base_path)
        painter.fillRect(base_rect, sheen)
        painter.restore()

    cx = s * 0.5
    cy = s * 0.5

    # 5) 双同心光纤轨：外环（5H 液态霜白）+ 内环（Weekly 哑光钛银）
    outer_r = box * (0.345 if is_tiny else 0.335)
    outer_w = max(2.2, box * (0.105 if is_tiny else 0.084))
    inner_r = box * (0.205 if is_tiny else 0.218)
    inner_w = max(1.8, box * (0.090 if is_tiny else 0.070))

    # 暗槽底座
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(255, 255, 255, 28), outer_w))
    painter.drawEllipse(QPointF(cx, cy), outer_r, outer_r)

    painter.setPen(QPen(QColor(255, 255, 255, 18), inner_w))
    painter.drawEllipse(QPointF(cx, cy), inner_r, inner_r)

    # 亮弧
    _draw_arc_with_cap(
        painter, cx, cy, outer_r, outer_w,
        start_deg_cw_from_top=0.0, sweep_deg_cw=278.0,
        c_start="#B6BECB", c_end="#FFFFFF", tip_glow=(size >= 48),
    )
    _draw_arc_with_cap(
        painter, cx, cy, inner_r, inner_w,
        start_deg_cw_from_top=0.0, sweep_deg_cw=312.0,
        c_start="#5C626E", c_end="#9CA4B3", tip_glow=False,
    )

    # 6) 中心标志核心：微缩黑曜石横胶囊 + 苹果翡翠绿在线光点
    if size >= 32:
        pill_w = box * 0.21
        pill_h = box * 0.072
        pill_rect = QRectF(cx - pill_w * 0.5, cy - pill_h * 0.5, pill_w, pill_h)
        pill_r = pill_h * 0.5

        pill_grad = QLinearGradient(0.0, pill_rect.top(), 0.0, pill_rect.bottom())
        pill_grad.setColorAt(0.0, QColor("#22262F"))
        pill_grad.setColorAt(1.0, QColor("#0E1014"))
        painter.setPen(QPen(QColor(255, 255, 255, 58), max(0.8, s * 0.004)))
        painter.setBrush(pill_grad)
        painter.drawRoundedRect(pill_rect, pill_r, pill_r)

        dot_r = pill_h * 0.28
        dot_x = pill_rect.left() + pill_h * 0.5
        dot_y = cy

        # 翡翠绿微光晕
        glow_r = dot_r * 2.6
        dg = QRadialGradient(dot_x, dot_y, glow_r)
        dg.setColorAt(0.0, QColor(48, 209, 88, 125))
        dg.setColorAt(1.0, QColor(48, 209, 88, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dg)
        painter.drawEllipse(QPointF(dot_x, dot_y), glow_r, glow_r)

        painter.setBrush(QColor("#30D158"))
        painter.drawEllipse(QPointF(dot_x, dot_y), dot_r, dot_r)

        # 微缩右槽霜白横条
        bar_x = dot_x + dot_r * 2.1
        bar_w = pill_rect.right() - pill_h * 0.38 - bar_x
        bar_h = max(1.0, pill_h * 0.26)
        if bar_w > bar_h:
            painter.setBrush(QColor(255, 255, 255, 210))
            painter.drawRoundedRect(QRectF(bar_x, cy - bar_h * 0.5, bar_w, bar_h), bar_h * 0.5, bar_h * 0.5)
    else:
        # 16px / 24px 极小尺寸：保留清晰翡翠绿中心高对比指示点
        dot_r = max(1.5, box * 0.072)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#30D158"))
        painter.drawEllipse(QPointF(cx, cy), dot_r, dot_r)

    painter.end()
    return pix


def _pixmap_to_png_bytes(pix: QPixmap) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pix.save(buf, "PNG")
    data = bytes(buf.data())
    buf.close()
    return data


def _write_multi_size_ico(out_path: Path, sizes: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)) -> None:
    """使用标准 Vista+ PNG-in-ICO 格式打包多分辨率锐利图标（零第三方依赖）"""
    png_blobs = [(sz, _pixmap_to_png_bytes(render_app_icon_pixmap(sz))) for sz in sizes]
    count = len(png_blobs)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries: list[bytes] = []
    for sz, blob in png_blobs:
        w_byte = 0 if sz >= 256 else sz
        h_byte = 0 if sz >= 256 else sz
        entry = struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(blob), offset)
        entries.append(entry)
        offset += len(blob)

    out_path.write_bytes(header + b"".join(entries) + b"".join(blob for _, blob in png_blobs))


def main() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication.instance() or QGuiApplication([])
    _ = app

    out_dir = Path(__file__).resolve().parent.parent / "assets"
    out_dir.mkdir(parents=True, exist_ok=True)

    png_path = out_dir / "app_icon.png"
    ico_path = out_dir / "app_icon.ico"

    render_app_icon_pixmap(512).save(str(png_path), "PNG")
    _write_multi_size_ico(ico_path)

    if sys.platform == "darwin":
        iconset = out_dir / "app_icon.iconset"
        iconset.mkdir(parents=True, exist_ok=True)
        for sz in (16, 32, 64, 128, 256, 512):
            render_app_icon_pixmap(sz).save(str(iconset / f"icon_{sz}x{sz}.png"), "PNG")
            if sz <= 256:
                render_app_icon_pixmap(sz * 2).save(str(iconset / f"icon_{sz}x{sz}@2x.png"), "PNG")
        icns_path = out_dir / "app_icon.icns"
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns_path)], check=False)

    print(f"Generated Apple Titanium Monochrome icons in {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
