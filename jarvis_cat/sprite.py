"""The cat, drawn with QPainter so there are no image assets to ship.

Design space is 200 x 200. A black cat with glowing cyan eyes and a small
arc-reactor tag on the collar.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient)

BODY = QColor("#1a1f2b")
BODY_LIGHT = QColor("#2a3244")
RIM = QColor("#43506e")
CYAN = QColor("#00e5ff")
PINK = QColor("#d98aa0")
NO_PEN = Qt.PenStyle.NoPen


def _ear(p: QPainter, mirror: bool, twitch: float) -> None:
    def x(v: float) -> float:
        return 200 - v if mirror else v

    path = QPainterPath()
    path.moveTo(x(56), 74)
    path.quadTo(x(46), 40, x(54), 14)
    path.quadTo(x(82), 26, x(98), 54)
    path.closeSubpath()
    inner = QPainterPath()
    inner.moveTo(x(62), 62)
    inner.quadTo(x(58), 42, x(59), 28)
    inner.quadTo(x(76), 38, x(86), 56)
    inner.closeSubpath()
    p.save()
    if mirror:
        p.translate(150, 60)
        p.rotate(twitch * 9)
        p.translate(-150, -60)
    p.setPen(QPen(RIM, 1.4))
    p.setBrush(BODY)
    p.drawPath(path)
    p.setPen(NO_PEN)
    p.setBrush(PINK)
    p.drawPath(inner)
    p.restore()


def _eye(p: QPainter, cx: float, cy: float, openness: float, glow: float, closed: bool) -> None:
    if closed or openness < 0.12:
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(CYAN, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        arc = QPainterPath()
        arc.moveTo(cx - 10, cy)
        arc.quadTo(cx, cy + 7, cx + 10, cy)
        p.drawPath(arc)
        return
    halo = QRadialGradient(QPointF(cx, cy), 26)
    c0 = QColor(CYAN)
    c0.setAlpha(int(90 * glow))
    c1 = QColor(CYAN)
    c1.setAlpha(0)
    halo.setColorAt(0, c0)
    halo.setColorAt(1, c1)
    p.setPen(NO_PEN)
    p.setBrush(QBrush(halo))
    p.drawEllipse(QPointF(cx, cy), 26, 26)

    ry = 12.5 * openness
    iris = QRadialGradient(QPointF(cx, cy - 3), 14)
    iris.setColorAt(0, QColor("#b9fbff"))
    iris.setColorAt(1, QColor("#00cde6"))
    p.setBrush(QBrush(iris))
    p.drawEllipse(QPointF(cx, cy), 11, ry)
    p.setBrush(QColor("#06121a"))
    p.drawEllipse(QPointF(cx, cy), 2.8, ry * 0.92)
    if openness > 0.5:
        p.setBrush(QColor(255, 255, 255, 230))
        p.drawEllipse(QPointF(cx - 3.5, cy - 4.5), 2.6, 2.6)


def draw_cat(p: QPainter, size: float, t: float, state: str = "idle",
             blink: float = 0.0, talk: float = 0.0, twitch: float = 0.0) -> None:
    """Draw centred on (0, 0). state: idle | talk | work | sleep."""
    sleeping = state == "sleep"
    working = state == "work"
    p.save()
    p.scale(size / 200.0, size / 200.0)
    p.translate(-100, -100)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # ground shadow
    shadow = QRadialGradient(QPointF(100, 197), 64)
    shadow.setColorAt(0, QColor(0, 0, 0, 90))
    shadow.setColorAt(1, QColor(0, 0, 0, 0))
    p.setPen(NO_PEN)
    p.setBrush(QBrush(shadow))
    p.drawEllipse(QPointF(100, 197), 64, 9)

    breathe = math.sin(t * 2.0) * (1.6 if sleeping else 1.1)
    p.translate(0, breathe)

    # tail
    sway = math.sin(t * (7.0 if working else 2.2)) * (20 if working else 13)
    tail = QPainterPath()
    tail.moveTo(138, 176)
    tail.cubicTo(182 + sway * 0.5, 176, 190 + sway, 124, 160 + sway * 1.2, 106)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(BODY, 15, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPath(tail)
    p.setPen(QPen(RIM, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPoint(QPointF(160 + sway * 1.2, 106))

    # body
    body_fill = QLinearGradient(QPointF(0, 112), QPointF(0, 196))
    body_fill.setColorAt(0, BODY_LIGHT)
    body_fill.setColorAt(1, BODY)
    p.setPen(QPen(RIM, 1.4))
    p.setBrush(QBrush(body_fill))
    p.drawEllipse(QRectF(46, 110, 108, 86))

    # collar and reactor
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(0, 229, 255, 190), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    collar = QPainterPath()
    collar.moveTo(66, 124)
    collar.quadTo(100, 146, 134, 124)
    p.drawPath(collar)
    pulse = 0.65 + 0.35 * math.sin(t * 3.0)
    reactor = QRadialGradient(QPointF(100, 137), 11)
    reactor.setColorAt(0, QColor(255, 255, 255, 255))
    reactor.setColorAt(0.35, QColor(0, 229, 255, int(255 * pulse)))
    reactor.setColorAt(1, QColor(0, 229, 255, 0))
    p.setPen(NO_PEN)
    p.setBrush(QBrush(reactor))
    p.drawEllipse(QPointF(100, 137), 11, 11)

    # front paws
    tap = abs(math.sin(t * 11.0)) * 3.5 if working else 0.0
    p.setPen(QPen(RIM, 1.3))
    p.setBrush(BODY_LIGHT)
    p.drawEllipse(QPointF(80, 188 - (tap if working else 0)), 15, 9)
    p.drawEllipse(QPointF(120, 188 - (3.5 - tap if working else 0)), 15, 9)

    # head (tilts when asleep)
    p.save()
    if sleeping:
        p.translate(100, 124)
        p.rotate(9)
        p.translate(-100, -124)
        p.translate(0, 6)
    _ear(p, False, twitch)
    _ear(p, True, twitch)
    head_fill = QLinearGradient(QPointF(0, 52), QPointF(0, 132))
    head_fill.setColorAt(0, BODY_LIGHT)
    head_fill.setColorAt(1, BODY)
    p.setPen(QPen(RIM, 1.4))
    p.setBrush(QBrush(head_fill))
    p.drawEllipse(QRectF(52, 52, 96, 80))

    openness = 0.55 if working else 1.0
    openness *= (1.0 - blink)
    glow = 1.35 if working else (0.45 if sleeping else 1.0)
    _eye(p, 78, 92, openness, glow, sleeping)
    _eye(p, 122, 92, openness, glow, sleeping)

    # nose and mouth
    p.setPen(NO_PEN)
    p.setBrush(PINK)
    nose = QPainterPath()
    nose.moveTo(95, 105)
    nose.lineTo(105, 105)
    nose.lineTo(100, 111)
    nose.closeSubpath()
    p.drawPath(nose)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(190, 205, 235, 200), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    mouth = QPainterPath()
    mouth.moveTo(100, 111)
    mouth.lineTo(100, 114)
    mouth.moveTo(100, 114)
    mouth.quadTo(94, 121, 88, 115)
    mouth.moveTo(100, 114)
    mouth.quadTo(106, 121, 112, 115)
    p.drawPath(mouth)
    if talk > 0.05:
        p.setPen(NO_PEN)
        p.setBrush(QColor("#2a0f1a"))
        p.drawEllipse(QPointF(100, 119), 5.5, 1.5 + 5.5 * talk)

    # whiskers
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(200, 220, 255, 120), 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for dy, spread in ((0, -4), (7, 1), (14, 7)):
        p.drawLine(QPointF(70, 108 + dy * 0.45), QPointF(28, 104 + dy + spread))
        p.drawLine(QPointF(130, 108 + dy * 0.45), QPointF(172, 104 + dy + spread))
    p.restore()

    if sleeping:
        font = QFont("Segoe UI", 12)
        font.setBold(True)
        for i in range(3):
            ph = (t * 0.5 + i / 3.0) % 1.0
            col = QColor(0, 229, 255, int(230 * (1 - ph)))
            font.setPointSizeF(9 + ph * 9)
            p.setFont(font)
            p.setPen(col)
            p.drawText(QPointF(142 + ph * 24, 62 - ph * 46), "z")
    p.restore()
