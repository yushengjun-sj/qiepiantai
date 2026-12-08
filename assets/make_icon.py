#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成「切片台」macOS 应用图标：1024px 主图 + .iconset + .icns"""
import os, subprocess, sys

from PyQt6.QtCore import QRectF, QPointF, Qt
from PyQt6.QtGui import (QBrush, QColor, QImage, QLinearGradient, QPainter,
                         QPainterPath, QPen, QPolygonF)

SIZE = 1024
OUT_DIR = os.path.dirname(os.path.abspath(__file__))


def rounded_rect_path(x, y, w, h, r):
    p = QPainterPath()
    p.addRoundedRect(QRectF(x, y, w, h), r, r)
    return p


def draw_scissors(p, pivot, ring_up, ring_dn, tip_up, tip_dn, color):
    pen = QPen(color, 26, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawLine(ring_up, pivot)
    p.drawLine(pivot, tip_up)
    p.drawLine(ring_dn, pivot)
    p.drawLine(pivot, tip_dn)
    r1 = QRectF(ring_up.x() - 44, ring_up.y() - 44, 88, 88)
    r2 = QRectF(ring_dn.x() - 44, ring_dn.y() - 44, 88, 88)
    p.drawEllipse(r1)
    p.drawEllipse(r2)
    hole = QColor("#0a66c2")
    p.setPen(QPen(hole, 0))
    p.setBrush(QBrush(hole))
    p.drawEllipse(QRectF(ring_up.x() - 26, ring_up.y() - 26, 52, 52))
    p.drawEllipse(QRectF(ring_dn.x() - 26, ring_dn.y() - 26, 52, 52))
    p.setPen(QPen(color, 0))
    p.setBrush(QBrush(color))
    p.drawEllipse(QRectF(pivot.x() - 26, pivot.y() - 26, 52, 52))
    p.setPen(QPen(QColor("#0a66c2"), 0))
    p.setBrush(QBrush(QColor("#0a66c2")))
    p.drawEllipse(QRectF(pivot.x() - 10, pivot.y() - 10, 20, 20))


def render_icon(size):
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = size / SIZE

    bg = QLinearGradient(0, 0, SIZE, SIZE)
    bg.setColorAt(0.0, QColor("#4da3ff"))
    bg.setColorAt(0.45, QColor("#0a66c2"))
    bg.setColorAt(1.0, QColor("#06427e"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(bg))
    p.drawPath(rounded_rect_path(0, 0, SIZE, SIZE, 190))

    hl = QLinearGradient(0, 0, 0, SIZE * 0.6)
    hl.setColorAt(0.0, QColor(255, 255, 255, 70))
    hl.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.setBrush(QBrush(hl))
    p.drawPath(rounded_rect_path(0, 0, SIZE, SIZE, 190))

    p.scale(s, s)

    p.save()
    p.translate(SIZE / 2, 470)
    p.rotate(-6)
    strip_w, strip_h = 660, 300
    strip = QRectF(-strip_w / 2, -strip_h / 2, strip_w, strip_h)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#ffffff")))
    p.drawRoundedRect(strip, 26, 26)
    hole_w, hole_h, gap = 34, 52, 62
    x0 = -strip_w / 2 + 44
    p.setBrush(QBrush(QColor("#0a66c2")))
    for i in range(9):
        x = x0 + i * (hole_w + gap)
        p.drawRoundedRect(QRectF(x, -strip_h / 2 + 24, hole_w, hole_h), 8, 8)
        p.drawRoundedRect(QRectF(x, strip_h / 2 - 24 - hole_h, hole_w, hole_h), 8, 8)
    p.restore()

    draw_scissors(
        p,
        pivot=QPointF(560, 430),
        ring_up=QPointF(320, 300),
        ring_dn=QPointF(300, 600),
        tip_up=QPointF(800, 240),
        tip_dn=QPointF(820, 640),
        color=QColor("#ffffff"),
    )

    badge_c = QPointF(790, 760)
    grad = QLinearGradient(badge_c.x(), badge_c.y() - 130, badge_c.x(), badge_c.y() + 130)
    grad.setColorAt(0.0, QColor("#3ddc84"))
    grad.setColorAt(1.0, QColor("#27ae60"))
    p.setPen(QPen(QColor(255, 255, 255, 230), 14))
    p.setBrush(QBrush(grad))
    p.drawEllipse(QRectF(badge_c.x() - 128, badge_c.y() - 128, 256, 256))
    tri = QPolygonF([
        QPointF(badge_c.x() - 40, badge_c.y() - 62),
        QPointF(badge_c.x() - 40, badge_c.y() + 62),
        QPointF(badge_c.x() + 74, badge_c.y()),
    ])
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#ffffff")))
    p.drawPolygon(tri)

    p.end()
    return img


def main():
    big = render_icon(SIZE)
    png1024 = os.path.join(OUT_DIR, "AppIcon.png")
    big.save(png1024)
    print("PNG:", png1024)

    iconset = os.path.join(OUT_DIR, "AppIcon.iconset")
    os.makedirs(iconset, exist_ok=True)
    specs = [
        ("icon_16x16.png", 16), ("icon_16x16@2x.png", 32),
        ("icon_32x32.png", 32), ("icon_32x32@2x.png", 64),
        ("icon_128x128.png", 128), ("icon_128x128@2x.png", 256),
        ("icon_256x256.png", 256), ("icon_256x256@2x.png", 512),
        ("icon_512x512.png", 512), ("icon_512x512@2x.png", 1024),
    ]
    for name, sz in specs:
        big.scaled(sz, sz, Qt.AspectRatioMode.KeepAspectRatio,
                   Qt.TransformationMode.SmoothTransformation).save(
            os.path.join(iconset, name))

    icns = os.path.join(OUT_DIR, "AppIcon.icns")
    r = subprocess.run(["iconutil", "-c", "icns", iconset, "-o", icns],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("iconutil failed:", r.stderr)
        sys.exit(1)
    print("ICNS:", icns, os.path.getsize(icns), "bytes")
    subprocess.run(["rm", "-r", iconset])


if __name__ == "__main__":
    main()
