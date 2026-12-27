"""The webcam: open it, mirror it, hand frames to the renderer at a steady rate.

OpenCV's DirectShow backend is used on Windows at 720p30. A headless box has no
camera, so Synthetic feeds a moving test pattern with a person-shaped figure
through the same interface.
"""

from __future__ import annotations

import threading
import time

import numpy as np

W, H, FPS = 1280, 720, 30


class Camera:
    """A capture thread publishing mirrored RGB frames to one callback."""

    def __init__(self, index: int = 0, size: tuple = (W, H), fps: int = FPS):
        self.index, self.size, self.fps = index, size, fps
        self.on_frame = None
        self.running = False
        self.problem = ""
        self._cap = None
        self._thread: threading.Thread | None = None
        self.frames = 0

    def open(self) -> bool:
        try:
            import cv2
        except ImportError:
            self.problem = "opencv is not installed"
            return False
        cap = cv2.VideoCapture(self.index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(self.index)
        if not cap.isOpened():
            self.problem = "no camera on that index"
            return False
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.size[0])
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.size[1])
        cap.set(cv2.CAP_PROP_FPS, self.fps)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self._cap = cap
        return True

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        gap = 1.0 / max(1, self.fps)
        due = time.monotonic()
        while self.running:
            ok, bgr = self._cap.read()
            if not ok:
                self.problem = "the camera stopped answering"
                time.sleep(0.05)
                continue
            frame = np.ascontiguousarray(bgr[:, ::-1, ::-1])        # BGR to RGB and mirror in one step
            self.frames += 1
            if self.on_frame:
                try:
                    self.on_frame(frame)
                except Exception as exc:
                    self.problem = f"frame handler: {exc}"
            due += gap
            delay = due - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                due = time.monotonic()

    def stop(self) -> None:
        self.running = False
        if self._thread:
            self._thread.join(timeout=1.5)
            self._thread = None
        if self._cap is not None:
            self._cap.release()
            self._cap = None


class Synthetic:
    """Test source, same interface, no hardware."""

    def __init__(self, size: tuple = (W, H), fps: int = FPS):
        self.size, self.fps = size, fps
        self.on_frame = None
        self.running = False
        self.problem = ""
        self.frames = 0
        self._thread = None
        self._n = 0

    def open(self) -> bool:
        return True

    def start(self) -> None:
        self.running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        gap = 1.0 / max(1, self.fps)
        while self.running:
            frame = make_frame(self.size, self._n)
            self._n += 1
            self.frames += 1
            if self.on_frame:
                self.on_frame(frame)
            time.sleep(gap)

    def stop(self) -> None:
        self.running = False
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None


def make_frame(size: tuple = (W, H), n: int = 0) -> np.ndarray:
    """A room with a figure in it: enough structure for the mask, the shaders and the tests."""
    w, h = size
    yy = np.linspace(0, 1, h)[:, None]
    xx = np.linspace(0, 1, w)[None, :]
    frame = np.zeros((h, w, 3), np.uint8)
    frame[..., 0] = (40 + 30 * xx + 0 * yy).astype(np.uint8)
    frame[..., 1] = (46 + 24 * yy).astype(np.uint8)
    frame[..., 2] = (58 + 18 * (1 - yy)).astype(np.uint8)
    person = (((xx - 0.5) / 0.11) ** 2 + ((yy - 0.42) / 0.26) ** 2) < 1.0
    head = (((xx - 0.5) / 0.05) ** 2 + ((yy - 0.16) / 0.07) ** 2) < 1.0
    wobble = int(6 * np.sin(n / 9.0))
    if wobble:
        person = np.roll(person, wobble, axis=1)
        head = np.roll(head, wobble, axis=1)
    frame[person] = (150, 160, 175)
    frame[head] = (196, 170, 150)
    stripe = (np.arange(w) // max(4, w // 32) + n // 30) % 2 == 0
    frame[h - max(10, h // 12):, stripe] = (90, 80, 70)
    return frame
