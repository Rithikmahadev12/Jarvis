"""The teach screen. Shows frozen frames of your game, you step back to the moment the thing was on screen and
drag a box around it. That crop becomes a cue (see cues.py). Nothing is sent anywhere.

  Left / Right (or A / D, or the mouse wheel)   step through the last few seconds
  drag                                           draw the box
  Esc or right-click                             cancel
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

MIN_DRAG_PX = 6


def fit_rect(frame_w: int, frame_h: int, area_w: int, area_h: int, top_reserved: int = 0) -> tuple:
    """(x, y, scale) that letterboxes a frame into the area below a reserved header. Pure, tested."""
    avail_h = max(1, area_h - top_reserved)
    scale = min(area_w / frame_w, avail_h / frame_h)
    return (area_w - frame_w * scale) / 2, top_reserved + (avail_h - frame_h * scale) / 2, scale


def to_frame_box(p0: tuple, p1: tuple, fit: tuple, frame_w: int, frame_h: int) -> Optional[tuple]:
    """Two widget points to a (x0, y0, x1, y1) box in frame pixels, clamped. None if it is just a click."""
    ox, oy, s = fit
    xs = sorted(((p0[0] - ox) / s, (p1[0] - ox) / s))
    ys = sorted(((p0[1] - oy) / s, (p1[1] - oy) / s))
    x0, x1 = max(0, int(xs[0])), min(frame_w, int(xs[1]))
    y0, y1 = max(0, int(ys[0])), min(frame_h, int(ys[1]))
    if x1 - x0 < MIN_DRAG_PX or y1 - y0 < MIN_DRAG_PX:
        return None
    return x0, y0, x1, y1


class CuePicker(QWidget):
    picked = Signal(object, object)      # (frame bgr ndarray, (x0, y0, x1, y1) in that frame's pixels)
    cancelled = Signal()

    def __init__(self, frames: list, geometry: QRect, title: str = "Drag a box around it") -> None:
        super().__init__()
        self.frames = list(frames)
        self.idx = len(self.frames) - 1
        self.title = title
        self._imgs: dict = {}
        self._a: Optional[QPoint] = None
        self._b: Optional[QPoint] = None
        self._done = False
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setGeometry(geometry)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # ----- frames
    def _image(self, i: int) -> QImage:
        if i not in self._imgs:
            bgr = self.frames[i].bgr
            h, w = bgr.shape[:2]
            self._imgs[i] = QImage(bgr.data, w, h, w * 3, QImage.Format.Format_BGR888).copy()
        return self._imgs[i]

    def _fit(self) -> tuple:
        h, w = self.frames[self.idx].bgr.shape[:2]
        return fit_rect(w, h, self.width(), self.height(), 54)

    def step(self, delta: int) -> None:
        self.idx = min(max(self.idx + delta, 0), len(self.frames) - 1)
        self._a = self._b = None
        self.update()

    # ----- painting
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(8, 10, 14))
        if not self.frames:
            return
        ox, oy, s = self._fit()
        img = self._image(self.idx)
        p.drawImage(QRectF(ox, oy, img.width() * s, img.height() * s), img)
        p.setPen(QColor(235, 238, 245))
        p.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
        age = self.frames[-1].ts - self.frames[self.idx].ts
        when = "latest" if self.idx == len(self.frames) - 1 else f"{age:.1f}s earlier"
        p.drawText(QRect(16, 8, self.width() - 32, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f"{self.title}   ·   frame {self.idx + 1} of {len(self.frames)} ({when})")
        p.setFont(QFont("Segoe UI", 9))
        p.setPen(QColor(160, 170, 185))
        p.drawText(QRect(16, 30, self.width() - 32, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   "Left/Right steps back to the moment it was on screen. Drag a tight box around just that. Esc cancels.")
        if self._a is not None and self._b is not None:
            r = QRect(self._a, self._b).normalized()
            p.setBrush(QColor(110, 231, 183, 40))
            p.setPen(QPen(QColor(110, 231, 183), 2))
            p.drawRect(r)

    # ----- input
    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.RightButton:
            return self._finish(None)
        self._a = self._b = ev.position().toPoint()
        self.update()

    def mouseMoveEvent(self, ev) -> None:
        if self._a is not None:
            self._b = ev.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, ev) -> None:
        if self._a is None or ev.button() != Qt.MouseButton.LeftButton:
            return
        self._b = ev.position().toPoint()
        f = self.frames[self.idx]
        h, w = f.bgr.shape[:2]
        box = to_frame_box((self._a.x(), self._a.y()), (self._b.x(), self._b.y()), self._fit(), w, h)
        self._a = self._b = None
        if box is None:
            self.update()
            return
        self._finish((f.bgr, box))

    def keyPressEvent(self, ev) -> None:
        k = ev.key()
        if k == Qt.Key.Key_Escape:
            self._finish(None)
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_A):
            self.step(-1)
        elif k in (Qt.Key.Key_Right, Qt.Key.Key_D):
            self.step(1)

    def wheelEvent(self, ev) -> None:
        self.step(-1 if ev.angleDelta().y() > 0 else 1)

    def _finish(self, result) -> None:
        if self._done:
            return
        self._done = True
        self.hide()
        if result is None:
            self.cancelled.emit()
        else:
            self.picked.emit(*result)
        self.deleteLater()
