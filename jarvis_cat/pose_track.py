"""MediaPipe in, landmarks and boxes out, on its own thread.

Body landmarks drive the armour plates; the index fingertip drives the box pen. Runs at
a capped rate on a downscaled frame so it costs a few milliseconds and never blocks the
camera loop. MediaPipe and OpenCV are imported here only, so the rest of camfx stays
importable with just numpy and pillow.
"""

from __future__ import annotations

import threading
import time

import numpy as np
from PIL import Image

from .boxpen import BoxPen

POSE_EVERY = 1 / 20.0       # seconds between inferences
WORK_WIDTH = 480


def _shrink(frame: np.ndarray) -> np.ndarray:
    h, w = frame.shape[:2]
    if w <= WORK_WIDTH:
        return frame
    small = Image.fromarray(frame[:, :, ::-1]).resize((WORK_WIDTH, int(h * WORK_WIDTH / w)), Image.Resampling.BILINEAR)
    return np.ascontiguousarray(np.asarray(small)[:, :, ::-1])


class TrackRunner:
    """Owns the MediaPipe graphs. `step` is called from the camera loop with the frame."""

    def __init__(self, camfx) -> None:
        self.camfx = camfx
        self.pen = BoxPen()
        self.pose = None
        self.hands = None
        self.why = ""
        self.running = False
        self._thread = None
        self._frame = None
        self._fresh = threading.Event()
        self._next = 0.0

    def _open(self) -> bool:
        try:
            import mediapipe as mp
        except Exception as exc:
            self.why = f"mediapipe is not installed ({type(exc).__name__})"
            return False
        try:
            self.pose = mp.solutions.pose.Pose(model_complexity=0, enable_segmentation=False,
                                               min_detection_confidence=0.5, min_tracking_confidence=0.4)
            self.hands = mp.solutions.hands.Hands(model_complexity=0, max_num_hands=1,
                                                  min_detection_confidence=0.5, min_tracking_confidence=0.4)
            return True
        except Exception as exc:
            self.why = f"mediapipe would not start ({type(exc).__name__})"
            return False

    def start(self) -> bool:
        if not self._open():
            return False
        self.running = True
        self._thread = threading.Thread(target=self._loop, name="camfx-track", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self.running = False
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None
        for graph in (self.pose, self.hands):
            try:
                graph.close()
            except Exception:
                pass

    def step(self, frame: np.ndarray) -> None:
        """Hand the newest frame over; returns immediately."""
        now = time.monotonic()
        if now < self._next:
            return
        self._next = now + POSE_EVERY
        self._frame = frame
        self._fresh.set()

    def _box_armed(self) -> bool:
        return any(r.trigger == "box" for r in self.camfx.store.live())

    def _loop(self) -> None:
        while self.running:
            self._fresh.wait(timeout=0.25)
            self._fresh.clear()
            frame = self._frame
            if frame is None:
                continue
            try:
                self._infer(_shrink(frame))
            except Exception as exc:
                self.why = f"inference failed ({type(exc).__name__})"

    def _infer(self, small: np.ndarray) -> None:
        rgb = np.ascontiguousarray(small[:, :, ::-1])
        now = time.monotonic()
        points = {}
        result = self.pose.process(rgb)
        if result.pose_landmarks:
            for idx, lm in enumerate(result.pose_landmarks.landmark):
                points[idx] = (lm.x, lm.y, lm.visibility)
        self.camfx.set_landmarks(points)
        hand = None
        hres = self.hands.process(rgb)
        if hres.multi_hand_landmarks:
            tip = hres.multi_hand_landmarks[0].landmark[8]        # index fingertip
            hand = (tip.x, tip.y)
        self.camfx.set_hand(hand)
        if not self._box_armed():
            self.pen.reset()
            return
        closed = self.pen.feed(hand, now)
        if closed and self.camfx.on_box:
            self.camfx.on_box(closed)
