"""Live screen capture for the cat. Grabs frames locally and reports settled screens."""

from __future__ import annotations

import base64
import sys
from typing import Callable, Optional

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QImage

from .settle import GRID_H, GRID_W, SettleDetector

PREVIEW_WIDTH = 320          # first-stage downscale, keeps the 64x36 reduction cheap on 4K screens
MAX_SHOT_WIDTH = 1920        # same cap the cat already uses for a manual screen read


class ScreenWatcher(QObject):
    """Grabs the screen under the cursor about `fps` times a second.

    Nothing leaves this machine from here. `settled` fires once the screen
    has changed and then held still, and the owner decides what to do with it.
    """

    settled = Signal()

    def __init__(self, cfg: dict, mask_rects: Callable[[], list]) -> None:
        super().__init__()
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", False))
        self.debug = bool(cfg.get("debug", False))
        self.interval_ms = max(40, int(1000 / max(1.0, float(cfg.get("fps", 10)))))
        self.mask_rects = mask_rects
        self.detector = SettleDetector(
            change_threshold=float(cfg.get("change_threshold", 0.012)),
            settle_seconds=float(cfg.get("settle_seconds", 1.0)),
            cooldown_seconds=float(cfg.get("cooldown_seconds", 20.0)))
        self._screen_name = ""
        self._error_shown = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        if self.enabled and not self._timer.isActive():
            self.detector.reset()
            self._timer.start(self.interval_ms)

    def stop(self) -> None:
        self._timer.stop()
        self.detector.reset()

    def _current_screen(self):
        return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()

    def _grid(self, screen) -> Optional[np.ndarray]:
        shot = screen.grabWindow(0)
        if shot.isNull():
            return None
        img = shot.toImage()
        if img.width() > PREVIEW_WIDTH:
            img = img.scaledToWidth(PREVIEW_WIDTH, Qt.FastTransformation)
        img = img.scaled(GRID_W, GRID_H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        img = img.convertToFormat(QImage.Format_Grayscale8)
        raw = np.frombuffer(img.constBits(), dtype=np.uint8, count=img.bytesPerLine() * img.height())
        grid = raw.reshape(img.height(), img.bytesPerLine())[:, :img.width()].astype(np.float32)
        self._blank_cat(grid, screen)
        return grid

    def _blank_cat(self, grid: np.ndarray, screen) -> None:
        """Zero the cells under the cat's own windows so it can't trigger itself."""
        geo = screen.geometry()
        if geo.width() <= 0 or geo.height() <= 0:
            return
        for rect in self.mask_rects():
            x0 = max(0, int((rect.left() - geo.left()) / geo.width() * GRID_W))
            x1 = min(GRID_W, int((rect.right() - geo.left()) / geo.width() * GRID_W) + 1)
            y0 = max(0, int((rect.top() - geo.top()) / geo.height() * GRID_H))
            y1 = min(GRID_H, int((rect.bottom() - geo.top()) / geo.height() * GRID_H) + 1)
            if x1 > x0 and y1 > y0:
                grid[y0:y1, x0:x1] = 0.0

    def _tick(self) -> None:
        try:
            screen = self._current_screen()
            if screen is None:
                return
            if screen.name() != self._screen_name:        # cursor moved to another monitor
                self._screen_name = screen.name()
                self.detector.reset()
            grid = self._grid(screen)
            if grid is not None and self.detector.feed(grid):
                self.settled.emit()
        except Exception as exc:                          # one bad grab must not kill the loop
            if not self._error_shown:
                self._error_shown = True
                print(f"  watcher : capture error, still trying ({type(exc).__name__}: {exc})",
                      file=sys.stderr)

    def grab_png_b64(self) -> str:
        """Fresh full-resolution grab of the watched screen as base64 PNG, or '' on failure."""
        try:
            screen = self._current_screen()
            shot = screen.grabWindow(0)
            if shot.width() > MAX_SHOT_WIDTH:
                shot = shot.scaledToWidth(MAX_SHOT_WIDTH, Qt.SmoothTransformation)
            raw = QByteArray()
            buf = QBuffer(raw)
            buf.open(QIODevice.WriteOnly)
            shot.save(buf, "PNG")
            return base64.b64encode(bytes(raw)).decode()
        except Exception:
            return ""
