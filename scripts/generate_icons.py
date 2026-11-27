"""跨平台生成 Apple Titanium Monochrome 双环应用图标（Windows .ico 与 macOS .icns / PNG）"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap


def render_app_icon_pixmap(size: int = 512) -> QPixmap:
    """绘制高分辨率黑曜石双环应用图标"""
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    pad = size * 0.0625
    box = size - pad * 2.0
    radius = size * 0.22

    # 黑曜石圆角底座
    painter.setBrush(QColor("#0B0C0E"))
    painter.setPen(QColor(255, 255, 255, 38))
    painter.drawRoundedRect(int(round(pad)), int(round(pad)), int(round(box)), int(round(box)), radius, radius)

    pen = painter.pen()
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)

    # 外环（5H 液态霜白）
    outer_pad = size * 0.18
    outer_box = size - outer_pad * 2.0
    outer_w = max(4, int(round(size * 0.082)))
    pen.setWidth(outer_w)
    pen.setColor(QColor(255, 255, 255, 32))
    painter.setPen(pen)
    painter.drawArc(int(round(outer_pad)), int(round(outer_pad)), int(round(outer_box)), int(round(outer_box)), 0, 360 * 16)

    pen.setColor(QColor("#FFFFFF"))
    painter.setPen(pen)
    painter.drawArc(int(round(outer_pad)), int(round(outer_pad)), int(round(outer_box)), int(round(outer_box)), 90 * 16, int(round(-0.78 * 360 * 16)))

    # 内环（Weekly 哑光钛银）
    inner_pad = size * 0.325
    inner_box = size - inner_pad * 2.0
    inner_w = max(3, int(round(size * 0.068)))
    pen.setWidth(inner_w)
    pen.setColor(QColor(255, 255, 255, 24))
    painter.setPen(pen)
    painter.drawArc(int(round(inner_pad)), int(round(inner_pad)), int(round(inner_box)), int(round(inner_box)), 0, 360 * 16)

    pen.setColor(QColor("#8E95A2"))
    painter.setPen(pen)
    painter.drawArc(int(round(inner_pad)), int(round(inner_pad)), int(round(inner_box)), int(round(inner_box)), 90 * 16, int(round(-0.88 * 360 * 16)))

    painter.end()
    return pix


def main() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication.instance() or QGuiApplication([])
    _ = app

    out_dir = Path(__file__).resolve().parent.parent / "assets"
    out_dir.mkdir(parents=True, exist_ok=True)

    png_path = out_dir / "app_icon.png"
    ico_path = out_dir / "app_icon.ico"

    pix_512 = render_app_icon_pixmap(512)
    pix_512.save(str(png_path), "PNG")

    pix_256 = render_app_icon_pixmap(256)
    if not pix_256.save(str(ico_path), "ICO"):
        print("Warning: Qt ICO plugin unavailable, fallback skipped.", file=sys.stderr)

    if sys.platform == "darwin":
        iconset = out_dir / "app_icon.iconset"
        iconset.mkdir(parents=True, exist_ok=True)
        for sz in (16, 32, 64, 128, 256, 512):
            render_app_icon_pixmap(sz).save(str(iconset / f"icon_{sz}x{sz}.png"), "PNG")
            if sz <= 256:
                render_app_icon_pixmap(sz * 2).save(str(iconset / f"icon_{sz}x{sz}@2x.png"), "PNG")
        icns_path = out_dir / "app_icon.icns"
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns_path)], check=False)

    print(f"Generated icons in {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
