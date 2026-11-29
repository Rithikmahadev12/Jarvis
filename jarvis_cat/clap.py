"""Double-clap detection.

Only loudness is analysed. Audio is never stored or sent anywhere, except for
the short clip you record on purpose with the mic button in the command bar.

A clap is a short, sharp burst: it jumps well above the room's noise floor
and dies away within roughly 80 ms. Speech and music stay loud for longer, so
they fail the decay check. Two valid claps spaced min_gap..max_gap apart make
a double clap.
"""

from __future__ import annotations

import io
import threading
import time
import wave
from collections import deque
from typing import Callable, Optional

import numpy as np

SAMPLE_RATE = 16000
BLOCK_MS = 10
BLOCK = SAMPLE_RATE * BLOCK_MS // 1000          # 160 samples
DECAY_CHECK_S = 0.08
MAX_CAPTURE_S = 20


class ClapDetector:
    def __init__(self, sensitivity: float = 1.0, min_gap: float = 0.12,
                 max_gap: float = 0.75, cooldown: float = 1.5) -> None:
        sens = max(0.2, float(sensitivity))
        self.abs_peak = 0.05 / sens      # a clap must peak above this
        self.ratio = 5.0 / sens          # and exceed the noise floor by this factor
        self.min_gap, self.max_gap, self.cooldown = min_gap, max_gap, cooldown
        self.floor = 0.004
        self._calibrating = 30           # first 300 ms only measure the room
        self._state = "idle"
        self._onset_t = 0.0
        self._max_rms = 0.0
        self._last_clap: Optional[float] = None
        self._deaf_until = 0.0

    def feed(self, block: np.ndarray, now: float) -> bool:
        """Feed one block of float samples in [-1, 1]. True on a double clap."""
        rms = float(np.sqrt(np.mean(np.square(block)))) + 1e-9
        peak = float(np.max(np.abs(block)))

        if self._calibrating:
            self._calibrating -= 1
            self.floor = 0.9 * self.floor + 0.1 * max(rms, 0.001)
            return False

        if now < self._deaf_until:
            return False

        if self._state == "idle":
            if rms < self.floor * 2.5:
                self.floor = 0.985 * self.floor + 0.015 * rms
            loud = peak >= max(self.abs_peak, self.floor * self.ratio * 2.5) and rms >= self.abs_peak * 0.15
            if loud:
                self._state, self._onset_t, self._max_rms = "track", now, rms
            return False

        if self._state == "track":
            self._max_rms = max(self._max_rms, rms)
            if now - self._onset_t < DECAY_CHECK_S:
                return False
            if rms < max(self._max_rms * 0.3, self.floor * 2.0):
                self._state = "settle"
                return self._register(self._onset_t, now)
            self._state = "settle"       # still loud after 80 ms: speech or music
            return False

        if self._state == "settle" and rms < max(self.floor * 3.0, self.abs_peak * 0.2):
            self._state = "idle"
        return False

    def _register(self, onset: float, now: float) -> bool:
        prev = self._last_clap
        if prev is not None:
            gap = onset - prev
            if self.min_gap <= gap <= self.max_gap:
                self._last_clap = None
                self._deaf_until = now + self.cooldown
                return True
            if gap < self.min_gap:
                return False
        self._last_clap = onset
        return False


class ClapListener:
    """Owns the microphone stream. Also records push-to-talk clips."""

    def __init__(self, on_double_clap: Callable[[], None], on_error: Callable[[str], None],
                 device=None, **detector_kwargs) -> None:
        self._cb, self._err, self._device = on_double_clap, on_error, device
        self._det = ClapDetector(**detector_kwargs)
        self._stream = None
        self._buf: deque = deque()
        self._capturing = False
        self._capture_started = 0.0
        self._lock = threading.Lock()
        self.level = 0.0                 # latest rms, for --test-mic

    def start(self) -> bool:
        try:
            import sounddevice as sd
            self._stream = sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                blocksize=BLOCK, device=self._device, callback=self._audio)
            self._stream.start()
            return True
        except Exception as exc:  # no mic, no permission, no PortAudio
            self._err(f"{type(exc).__name__}: {exc}")
            return False

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _audio(self, indata, frames, time_info, status) -> None:
        mono = indata[:, 0]
        self.level = float(np.sqrt(np.mean(np.square(mono))))
        with self._lock:
            if self._capturing:
                self._buf.append(mono.copy())
                if time.monotonic() - self._capture_started > MAX_CAPTURE_S:
                    self._capturing = False
                return                    # no clap detection while recording
        if self._det.feed(mono, time.monotonic()):
            try:
                self._cb()
            except Exception:
                pass

    def start_capture(self) -> None:
        with self._lock:
            self._buf.clear()
            self._capturing = True
            self._capture_started = time.monotonic()

    def stop_capture(self) -> bytes:
        """Return the recorded clip as a 16 kHz mono WAV, or b'' if too short."""
        with self._lock:
            self._capturing = False
            chunks = list(self._buf)
            self._buf.clear()
        if not chunks:
            return b""
        pcm = np.clip(np.concatenate(chunks), -1.0, 1.0)
        if len(pcm) < SAMPLE_RATE * 0.3:
            return b""
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes((pcm * 32767).astype("<i2").tobytes())
        return out.getvalue()


def run_mic_test(sensitivity: float, device=None) -> None:
    """Terminal meter for tuning. Needs no Qt."""
    hits = []
    listener = ClapListener(lambda: hits.append(time.monotonic()), lambda m: print("mic error:", m),
                            device=device, sensitivity=sensitivity)
    if not listener.start():
        return
    print("Mic test. Clap twice. Ctrl+C to stop.\n")
    try:
        while True:
            bars = int(min(1.0, listener.level * 6) * 40)
            print(f"\r|{'#' * bars:<40}| {listener.level:0.3f}", end="", flush=True)
            if hits:
                hits.clear()
                print("\n  double clap detected\n")
            time.sleep(0.05)
    except KeyboardInterrupt:
        print()
    finally:
        listener.stop()
