"""Offline "hey jarvis" detection. Audio never leaves the machine."""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable

import numpy as np

CHUNK = 1280  # 80 ms at 16 kHz, the size openwakeword expects


class WakeWord:
    def __init__(self, on_wake: Callable[[], None], threshold: float = 0.5) -> None:
        self.on_wake, self.threshold = on_wake, threshold
        self._q: queue.Queue = queue.Queue(maxsize=200)
        self._model = None

    def start(self) -> bool:
        try:
            from openwakeword.model import Model
            try:
                self._model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
            except Exception:  # first run from source: fetch the model once
                from openwakeword import utils
                utils.download_models(["hey_jarvis_v0.1"])
                self._model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        except Exception as exc:
            print(f"  wake    : off ({type(exc).__name__}: {exc})")
            return False
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def feed(self, block: np.ndarray) -> None:
        """Called from the audio thread, so it only queues."""
        try:
            self._q.put_nowait(block)
        except queue.Full:
            pass

    def _run(self) -> None:
        buf = np.zeros(0, dtype="float32")
        quiet_until = 0.0
        while True:
            buf = np.concatenate([buf, self._q.get()])
            while len(buf) >= CHUNK:
                chunk, buf = buf[:CHUNK], buf[CHUNK:]
                pcm = (np.clip(chunk, -1.0, 1.0) * 32767).astype(np.int16)
                score = max(self._model.predict(pcm).values(), default=0.0)
                if score >= self.threshold and time.monotonic() >= quiet_until:
                    quiet_until = time.monotonic() + 2.5
                    self._model.reset()
                    self.on_wake()
