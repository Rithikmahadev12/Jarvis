"""Draws the pixel-art cat (frames come from pixelcat.py)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from .pixelcat import frame

_cache: dict = {}


def _image(key: tuple) -> QImage:
    img = _cache.get(key)
    if img is None:
        w, h, raw = frame(*key)
        img = QImage(raw, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
        _cache[key] = img
    return img


def draw_cat(p: QPainter, size: float, t: float, state: str = "idle",
             blink: float = 0.0, talk: float = 0.0, twitch: float = 0.0) -> None:
    """Draw centred on (0, 0). state: idle | talk | work | sleep."""
    working, sleeping = state == "work", state == "sleep"

    if sleeping:
        eyes = "sleep"
    elif working:
        eyes = "narrow"
    else:
        eyes = "blink" if blink > 0.5 else "open"
    mouth = "open" if (state == "talk" and talk > 0.5) else "closed"
    step = 0.12 if working else 0.4
    tail = (0, 1, 2, 1)[int(t / step) % 4] if not sleeping else 0
    paw = (int(t / 0.14) % 2 + 1) if working else 0
    img = _image((eyes, mouth, tail, paw))

    bob = round(math.sin(t * 2.0) * (size * 0.012)) if not working else 0
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    shadow = QColor(0, 0, 0, 70)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(shadow)
    p.drawEllipse(QPointF(0, size * 0.47), size * 0.34, size * 0.045)

    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    p.drawImage(QRectF(-size / 2, -size / 2 + bob, size, size), img)

    if sleeping:
        font = QFont("Consolas", 12)
        font.setBold(True)
        for i in range(3):
            ph = (t * 0.5 + i / 3.0) % 1.0
            font.setPointSizeF(8 + ph * 8)
            p.setFont(font)
            p.setPen(QColor(0, 229, 255, int(230 * (1 - ph))))
            p.drawText(QPointF(size * 0.3 + ph * 22, -size * 0.3 - ph * 40), "z")
    p.restore()
