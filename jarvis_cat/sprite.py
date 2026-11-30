"""Draws the Jarvis cat: white fluffy cat, round black shades, black shirt that says jarvis.

Pure QPainter vector art in a 100 x 100 unit box centred on (0, 0). No image assets.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

FUR = QColor(250, 250, 252)
FUR_SHADE = QColor(222, 224, 232)
LINE = QColor(34, 36, 48)
PINK = QColor(244, 170, 190)
SHIRT = QColor(14, 14, 18)
GLASS = QColor(8, 8, 10)


def _pen(width: float = 1.3) -> QPen:
    pen = QPen(LINE, width)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    return pen


def _tail(p: QPainter, t: float, sleeping: bool) -> None:
    swing = 0.0 if sleeping else math.sin(t * 2.4) * 5.0
    path = QPainterPath(QPointF(14, 34))
    path.cubicTo(QPointF(34, 36), QPointF(46 + swing, 30), QPointF(44 + swing, 16))
    path.cubicTo(QPointF(43 + swing, 10), QPointF(38 + swing, 10), QPointF(37 + swing, 14))
    p.setBrush(Qt.BrushStyle.NoBrush)
    outer = QPen(LINE, 9.6)
    outer.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(outer)
    p.drawPath(path)
    inner = QPen(FUR, 7.2)
    inner.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(inner)
    p.drawPath(path)


def draw_cat(p: QPainter, size: float, t: float, state: str = "idle",
             blink: float = 0.0, talk: float = 0.0, twitch: float = 0.0) -> None:
    """Draw centred on (0, 0). state: idle | talk | work | sleep."""
    working, sleeping, talking = state == "work", state == "sleep", state == "talk"
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    k = size / 100.0
    bob = 0.0 if working else math.sin(t * 2.0) * 0.9
    p.scale(k, k)

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0, 60))
    p.drawEllipse(QPointF(0, 47), 24, 3.4)

    p.translate(0, bob)
    _tail(p, t, sleeping)

    # feet
    p.setPen(_pen())
    p.setBrush(FUR)
    p.drawEllipse(QPointF(-10, 44), 8.5, 5)
    p.drawEllipse(QPointF(10, 44), 8.5, 5)

    # arms (behind the shirt edges), tapping when working
    tap = math.sin(t * 14) * 2.0 if working else 0.0
    for sx, off in ((-1, tap), (1, -tap)):
        p.setBrush(FUR)
        p.drawRoundedRect(QRectF(sx * 21 - 4.5, 17 + off, 9, 19), 4.5, 4.5)

    # shirt
    body = QPainterPath()
    body.moveTo(-17, 7)                    # collar sits under the chin so the head never floats
    body.cubicTo(-21, 21, -20, 36, -15, 42)
    body.lineTo(15, 42)
    body.cubicTo(20, 36, 21, 21, 17, 7)
    body.closeSubpath()
    p.setPen(_pen())
    p.setBrush(SHIRT)
    p.drawPath(body)
    p.setBrush(SHIRT)
    for sx in (-1, 1):                     # sleeves
        p.drawRoundedRect(QRectF(sx * 20.5 - 5.5, 12.5, 11, 9), 3.5, 3.5)

    font = QFont("Segoe UI", 1)
    font.setBold(True)
    font.setPointSizeF(6.4)
    p.setFont(font)
    p.setPen(QColor(255, 255, 255))
    p.drawText(QRectF(-17, 20, 34, 14), Qt.AlignmentFlag.AlignCenter, "jarvis")

    # head: fluffy outline built from the base ellipse plus cheek and brow tufts
    p.save()
    p.translate(0, 5)                      # chin overlaps the collar so the head never floats
    head_c = QPointF(0, -14)
    p.setPen(_pen())
    p.setBrush(FUR)
    for ex in (-1, 1):                     # ears
        ear = QPainterPath()
        ear.moveTo(ex * 24, -26)
        ear.lineTo(ex * 21, -47)
        ear.lineTo(ex * 7, -35)
        ear.closeSubpath()
        p.drawPath(ear)
        inner = QPainterPath()
        inner.moveTo(ex * 20.5, -30)
        inner.lineTo(ex * 19, -42)
        inner.lineTo(ex * 11, -34)
        inner.closeSubpath()
        p.setBrush(PINK)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPath(inner)
        p.setPen(_pen())
        p.setBrush(FUR)
    ear_flick = math.sin(t * 5.0) * 1.2 * twitch
    p.drawEllipse(head_c, 27, 22.5)
    for ex in (-1, 1):                     # cheek fluff
        p.drawEllipse(QPointF(ex * 23, -7 + ear_flick), 6.5, 5.5)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(head_c, 26, 21.5)

    # sunglasses
    lens_y = -13.5
    p.setPen(QPen(GLASS, 1.6))
    p.drawLine(QPointF(-4, lens_y), QPointF(4, lens_y))
    p.drawLine(QPointF(-19.5, lens_y - 1), QPointF(-26, lens_y - 3))
    p.drawLine(QPointF(19.5, lens_y - 1), QPointF(26, lens_y - 3))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(GLASS)
    squash = 0.25 if sleeping else (0.7 if (working or blink > 0.5) else 1.0)
    for lx in (-11.5, 11.5):
        p.drawEllipse(QPointF(lx, lens_y), 8.6, 8.6 * squash)
    if not sleeping:
        p.setBrush(QColor(255, 255, 255, 235))
        for lx in (-11.5, 11.5):
            p.drawEllipse(QPointF(lx - 3.2, lens_y - 3.0 * squash), 1.7, 1.7 * squash)

    # nose and mouth
    p.setBrush(PINK)
    p.drawEllipse(QPointF(0, -5.2), 2.1, 1.6)
    p.setPen(QPen(LINE, 1.1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    mouth = QPainterPath(QPointF(-3.2, -2.6))
    mouth.quadTo(QPointF(-1.6, -0.6), QPointF(0, -3.2))
    mouth.quadTo(QPointF(1.6, -0.6), QPointF(3.2, -2.6))
    p.drawPath(mouth)
    if talking and talk > 0.5:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(120, 40, 60))
        p.drawEllipse(QPointF(0, -0.6), 2.6, 2.2)

    p.restore()

    if sleeping:
        z = QFont("Segoe UI", 1)
        z.setBold(True)
        for i in range(3):
            ph = (t * 0.5 + i / 3.0) % 1.0
            z.setPointSizeF(4 + ph * 5)
            p.setFont(z)
            p.setPen(QColor(255, 255, 255, int(230 * (1 - ph))))
            p.drawText(QPointF(26 + ph * 12, -34 - ph * 22), "z")
    p.restore()
