"""frames.py - rolling screen capture into a bounded ring buffer.

Design lifted from Open Skydive: capture runs continuously in its own thread and
the planner only ever reads *the latest* frame. The important part is not the
buffer, it is the timestamp rule.

Every frame records when its capture STARTED and when it FINISHED, both on the
monotonic clock. When input is sent we record that moment. A frame is only
allowed to count as *evidence* that the input did something if its capture
finished strictly after the input was sent -- a frame grabbed 40 ms before the
click landed shows the old page and will happily "prove" a step that never
happened.

Ring buffer is bounded on purpose: unbounded capture on a 4K panel is a memory
leak with extra steps.
"""

from __future__ import annotations

import collections
import dataclasses
import os
import threading
import time
from typing import Callable, Deque, Optional

DEFAULT_FPS = 4.0
DEFAULT_RING = 8
MAX_RING = 120

# Region: (left, top, width, height) in virtual-screen pixels, or None for all.
Region = Optional[tuple]


class FrameError(RuntimeError):
    pass


@dataclasses.dataclass(slots=True)
class Frame:
    seq: int
    ts: float           # monotonic, capture start
    ts_end: float       # monotonic, capture finished
    image: object       # PIL.Image
    width: int
    height: int
    label: str = ""

    @property
    def age(self) -> float:
        return time.monotonic() - self.ts_end

    @property
    def centre(self) -> tuple:
        return (self.width // 2, self.height // 2)

    def to_png(self) -> bytes:
        import io

        buf = io.BytesIO()
        self.image.save(buf, format="PNG")
        return buf.getvalue()


# --------------------------------------------------------------------------
# capture backends
# --------------------------------------------------------------------------


class Backend:
    """A thing that can hand back one PIL image of the screen."""

    name = "base"

    def grab(self):
        raise NotImplementedError

    def close(self) -> None:
        pass


class MssBackend(Backend):
    """Fastest Windows/Linux path. mss is optional."""

    name = "mss"

    def __init__(self, region: Region = None, monitor: int = 1):
        import mss  # type: ignore

        self._mss = mss.mss()
        self.region = region
        self.monitor = monitor

    def grab(self):
        from PIL import Image

        if self.region:
            left, top, width, height = self.region
            box = {"left": left, "top": top, "width": width, "height": height}
        else:
            box = self._mss.monitors[self.monitor]
        shot = self._mss.grab(box)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def close(self) -> None:
        try:
            self._mss.close()
        except Exception:
            pass


class PilBackend(Backend):
    """Slower fallback that ships with Pillow on Windows. Still fine at 4 fps."""

    name = "pillow"

    def __init__(self, region: Region = None, monitor: int = 1):
        self.region = region
        self.monitor = monitor
        self._all: Optional[tuple] = None

    def _virtual_box(self) -> tuple:
        if self._all is None:
            from PIL import ImageGrab

            self._all = ImageGrab.grab().size
        return (0, 0) + self._all

    def grab(self):
        from PIL import ImageGrab

        if self.region:
            left, top, width, height = self.region
            box = (left, top, left + width, top + height)
        else:
            box = self._virtual_box()
        return ImageGrab.grab(bbox=box, all_screens=True)


class SimBackend(Backend):
    """Test backend: calls a producer function instead of touching a screen."""

    name = "sim"

    def __init__(self, producer: Callable[[int], object], fail_after: int = 0):
        self.producer = producer
        self.fail_after = fail_after
        self.seq = 0

    def grab(self):
        self.seq += 1
        if self.fail_after and self.seq > self.fail_after:
            raise FrameError("sim backend exhausted")
        return self.producer(self.seq)


def pick_backend(region: Region = None, monitor: int = 1, sim: Callable = None) -> Backend:
    if sim is not None:
        return SimBackend(sim)
    try:
        return MssBackend(region, monitor)
    except Exception:
        pass
    try:
        return PilBackend(region, monitor)
    except Exception as exc:  # pragma: no cover - windows only
        raise FrameError(f"no usable capture backend: {exc}") from exc


# --------------------------------------------------------------------------
# the gate and the buffer
# --------------------------------------------------------------------------


class EvidenceGate:
    """Decides which frames may be used to judge the effect of an input."""

    __slots__ = ("_last_input", "_lock")

    def __init__(self) -> None:
        self._last_input: float = 0.0
        self._lock = threading.Lock()

    def mark_input(self) -> float:
        """Call immediately BEFORE sending input. Returns the stamp."""
        ts = time.monotonic()
        with self._lock:
            self._last_input = ts
        return ts

    @property
    def last_input(self) -> float:
        with self._lock:
            return self._last_input

    def idle_for(self) -> float:
        return time.monotonic() - self.last_input

    def eligible(self, frame: Optional[Frame]) -> bool:
        if frame is None:
            return False
        return frame.ts_end > self.last_input

    def stale_reason(self, frame: Optional[Frame]) -> str:
        if frame is None:
            return "no frame"
        if frame.ts_end <= self.last_input:
            delta = int((self.last_input - frame.ts_end) * 1000)
            return f"frame captured {delta} ms before input, too early to prove anything"
        return ""


class FrameSource:
    """Continuous capture thread + bounded ring buffer + evidence gate."""

    def __init__(
        self,
        backend: Backend,
        fps: float = DEFAULT_FPS,
        ring: int = DEFAULT_RING,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.backend = backend
        self.fps = max(0.5, float(fps))
        self.ring: Deque[Frame] = collections.deque(maxlen=max(2, min(MAX_RING, int(ring))))
        self.gate = EvidenceGate()
        self._clock = clock
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._seq = 0
        self.frames = 0
        self.errors = 0
        self.last_error = ""

    # -- lifecycle -------------------------------------------------------
    def start(self) -> "FrameSource":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="frames", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout)
        try:
            self.backend.close()
        except Exception:
            pass

    def __enter__(self) -> "FrameSource":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # -- capture ---------------------------------------------------------
    def _run(self) -> None:
        interval = 1.0 / self.fps
        while not self._stop.is_set():
            start = self._clock()
            try:
                image = self.backend.grab()
                width, height = image.size
                frame = Frame(
                    seq=self._next_seq(),
                    ts=start,
                    ts_end=self._clock(),
                    image=image,
                    width=width,
                    height=height,
                )
                with self._lock:
                    self.ring.append(frame)
                    self.frames += 1
            except Exception as exc:
                self.errors += 1
                self.last_error = str(exc)
            spent = self._clock() - start
            self._stop.wait(max(0.0, interval - spent))

    def _next_seq(self) -> int:
        with self._lock:
            self._seq += 1
            return self._seq

    # -- reads -----------------------------------------------------------
    def latest(self) -> Optional[Frame]:
        with self._lock:
            return self.ring[-1] if self.ring else None

    def latest_after(self, ts: float) -> Optional[Frame]:
        with self._lock:
            for frame in reversed(self.ring):
                if frame.ts_end > ts:
                    return frame
            return None

    def latest_eligible(self) -> Optional[Frame]:
        return self.latest_after(self.gate.last_input)

    def wait_eligible(self, timeout: float = 2.0, poll: float = 0.02) -> Optional[Frame]:
        """Block until a frame exists that post-dates the last input."""
        deadline = self._clock() + timeout
        while self._clock() < deadline:
            frame = self.latest_eligible()
            if frame is not None:
                return frame
            self._stop.wait(poll)
        return None

    def stats(self) -> dict:
        with self._lock:
            buf = len(self.ring)
        return {
            "frames": self.frames,
            "errors": self.errors,
            "buffered": buf,
            "fps": self.fps,
            "backend": self.backend.name,
            "last_error": self.last_error,
        }


def probe(seconds: float = 1.0, fps: float = DEFAULT_FPS) -> dict:
    """Quick sanity check that capture actually produces frames here."""
    from PIL import Image, ImageDraw

    def producer(seq: int):
        img = Image.new("RGB", (160, 90), (20, 20, 20))
        ImageDraw.Draw(img).text((5, 5), f"frame {seq}", fill=(255, 255, 255))
        return img

    source = FrameSource(pick_backend(sim=producer), fps=fps).start()
    time.sleep(seconds)
    source.stop()
    out = source.stats()
    out["have"] = source.latest() is not None
    return out


if __name__ == "__main__":  # tiny manual check
    from PIL import Image, ImageDraw

    def tick(seq: int):
        img = Image.new("RGB", (320, 180), (8, 8, 8))
        ImageDraw.Draw(img).text((10, 10), f"f{seq}", fill=(255, 255, 255))
        return img

    src = FrameSource(pick_backend(sim=tick), fps=10).start()
    time.sleep(0.3)
    before = src.latest()
    stamp = src.gate.mark_input()
    time.sleep(0.25)
    after = src.wait_eligible(1.0)
    print("gate rejects old frame:", not src.gate.eligible(before), "|", src.gate.stale_reason(before))
    print("gate accepts new frame:", src.gate.eligible(after))
    print("elapsed marker honoured:", after is not None and after.ts_end > stamp)
    print(src.stats())
    src.stop()
