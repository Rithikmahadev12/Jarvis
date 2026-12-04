"""Screen capture for the coach and learned cues: as many frames per second as this PC can sustain.

Nothing in here knows about any game. The engine follows a window (GeForce NOW by default, else whatever
window you are playing in), grabs it on its own thread, and publishes frames to whoever subscribed.

How it picks its speed. A governor starts at the ceiling (60 fps) and measures what each loop really costs
(grab + everything the subscribers do with the frame) and how much CPU this process is using. It drops to
what the machine can sustain with 20% headroom, climbs back slowly when there is room, and idles down to a
low rate only while the picture is completely still, jumping straight back up the moment anything moves.
So it is always running at the best rate your computer can actually hold, not a fixed number.

Backends, best first:  dxcam (DXGI Desktop Duplication, GPU, needs `pip install dxcam`, primary monitor)
                       mss   (works everywhere, a bit slower, any monitor)
Whichever opens is reported in `engine.stats["backend"]`. If one fails mid-session the next takes over.

Frames are published already shrunk to `analysis_width` (default 1280) in BGR. A short ring of recent
frames is kept (about 4 a second for 6 seconds) so a cue can be taught from a moment that just passed.
"""

from __future__ import annotations

import base64
import ctypes
import os
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

try:
    import cv2
except ImportError:                     # pure helpers still import; the engine refuses to start without it
    cv2 = None

DEFAULTS: dict = {
    "ceiling_fps": 60.0,
    "floor_fps": 5.0,
    "idle_fps": 12.0,          # used only while the picture is completely still
    "idle_after_s": 4.0,
    "cpu_budget_cores": 1.0,   # this process may use about this many cores for capture and analysis
    "analysis_width": 1280,
    "ring_seconds": 6.0,
    "window_hints": ["GeForce NOW"],
    "change_threshold": 0.004, # mean pixel change (0 to 1) between thumbnails that counts as "moved"
}
RING_STEP_S = 0.25             # one ring frame per quarter second keeps memory near 70 MB at 1280 wide
THUMB = (32, 18)
MIN_W, MIN_H = 160, 90
WDA_EXCLUDEFROMCAPTURE = 0x11


# --------------------------------------------------------------------------------------- geometry
@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    width: int
    height: int

    def usable(self) -> bool:
        return self.width >= MIN_W and self.height >= MIN_H

    def within(self, w: int, h: int) -> bool:
        return self.left >= 0 and self.top >= 0 and self.left + self.width <= w and self.top + self.height <= h


@dataclass(frozen=True)
class Target:
    rect: Rect
    title: str = ""
    hwnd: int = 0


_user32 = ctypes.windll.user32 if sys.platform == "win32" else None


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def screen_size() -> tuple:
    """Primary monitor size in physical pixels."""
    if _user32 is not None:
        return int(_user32.GetSystemMetrics(0)), int(_user32.GetSystemMetrics(1))
    try:
        import mss
        with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
            m = sct.monitors[1]
            return int(m["width"]), int(m["height"])
    except Exception:
        return 1920, 1080


def _client_rect(hwnd: int) -> Optional[Rect]:
    rc, pt = _RECT(), _POINT(0, 0)
    h = ctypes.c_void_p(hwnd)
    if not _user32.GetClientRect(h, ctypes.byref(rc)) or not _user32.ClientToScreen(h, ctypes.byref(pt)):
        return None
    return Rect(int(pt.x), int(pt.y), int(rc.right - rc.left), int(rc.bottom - rc.top))


def _title_of(hwnd: int) -> str:
    n = _user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd))
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(ctypes.c_void_p(hwnd), buf, n + 1)
    return buf.value


def _pid_of(hwnd: int) -> int:
    pid = ctypes.c_ulong(0)
    _user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    return int(pid.value)


def _visible_windows() -> list:
    out: list = []
    proc_t = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def each(hwnd, _lparam):
        h = int(hwnd or 0)
        if h and _user32.IsWindowVisible(ctypes.c_void_p(h)) and not _user32.IsIconic(ctypes.c_void_p(h)):
            title = _title_of(h)
            if title:
                out.append((h, title))
        return True

    _user32.EnumWindows(proc_t(each), 0)
    return out


def resolve_target(hints=(), own_pid: Optional[int] = None) -> Optional[Target]:
    """The window to watch: first one whose title contains a hint, else the foreground window (never our own),
    else the whole primary monitor. Off Windows it is just the primary monitor."""
    if _user32 is None:
        w, h = screen_size()
        return Target(Rect(0, 0, w, h), "screen")
    try:
        windows = _visible_windows()
        for hint in (str(x).lower() for x in hints if x):
            for hwnd, title in windows:
                if hint in title.lower() and (own_pid is None or _pid_of(hwnd) != own_pid):
                    rect = _client_rect(hwnd)
                    if rect and rect.usable():
                        return Target(rect, title, hwnd)
        fg = int(_user32.GetForegroundWindow() or 0)
        if fg and (own_pid is None or _pid_of(fg) != own_pid):
            rect = _client_rect(fg)
            if rect and rect.usable():
                return Target(rect, _title_of(fg), fg)
    except Exception:
        pass
    w, h = screen_size()
    return Target(Rect(0, 0, w, h), "screen")


def exclude_from_capture(hwnd: int) -> bool:
    """Hide one of our own windows from screen capture (Windows 10 2004+), so overlays never get in the way
    of the coach or a cue. The window stays fully visible to you."""
    if _user32 is None or not hwnd:
        return False
    try:
        return bool(_user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(hwnd)), WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


def focus_window(hwnd: int) -> None:
    """Hand the keyboard back to the game after one of our full-screen helpers closes."""
    if _user32 is not None and hwnd:
        try:
            _user32.SetForegroundWindow(ctypes.c_void_p(int(hwnd)))
        except Exception:
            pass


# --------------------------------------------------------------------------------------- governor
class FpsGovernor:
    """Pure speed control. update() returns the fps to aim for next. No clocks, no threads, fully testable."""

    def __init__(self, ceiling: float = 60.0, floor: float = 5.0, idle_fps: float = 12.0,
                 idle_after_s: float = 4.0, cpu_budget_cores: float = 1.0) -> None:
        self.ceiling = max(1.0, float(ceiling))
        self.floor = min(max(1.0, float(floor)), self.ceiling)
        self.idle_fps = min(max(self.floor, float(idle_fps)), self.ceiling)
        self.idle_after_s = float(idle_after_s)
        self.cpu_budget = max(0.1, float(cpu_budget_cores))
        self.target = self.ceiling
        self._busy: Optional[float] = None
        self._still_for = 0.0

    def update(self, busy_s: float, dt_s: float, moved: bool, cpu_cores: float = 0.0) -> float:
        """busy_s: time this loop spent working. dt_s: wall time of the loop. moved: did the picture change.
        cpu_cores: recent CPU use of this process in cores (0 if unknown)."""
        self._busy = busy_s if self._busy is None else 0.8 * self._busy + 0.2 * busy_s
        goal = min(self.ceiling, 0.8 / max(self._busy, 1e-4))            # 20% headroom
        if cpu_cores > self.cpu_budget:
            goal = min(goal, self.target * max(0.5, self.cpu_budget / cpu_cores))
        if moved:
            self._still_for = 0.0
        else:
            self._still_for += dt_s
            if self._still_for >= self.idle_after_s:
                goal = min(goal, self.idle_fps)
        goal = max(self.floor, goal)
        if goal < self.target:
            self.target = goal                                            # fall at once
        else:
            self.target = min(goal, self.target * 1.15 + 0.5)             # climb gently
        return self.target

    def wake(self) -> None:
        self._still_for = 0.0


# --------------------------------------------------------------------------------------- frames
@dataclass
class Frame:
    seq: int
    ts: float
    bgr: np.ndarray            # analysis size, BGR, do not modify
    thumb: np.ndarray          # 32x18 gray, for cheap "did it change" maths
    moved: bool
    delta: float               # mean thumbnail change since the previous frame, 0 to 1
    source_size: tuple         # (w, h) of the captured window before shrinking


def thumb_of(bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, THUMB, interpolation=cv2.INTER_AREA)


def thumb_delta(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16)))) / 255.0


def downscale(bgr: np.ndarray, max_w: int) -> np.ndarray:
    h, w = bgr.shape[:2]
    if w <= max_w:
        return bgr
    return cv2.resize(bgr, (max_w, max(1, round(h * max_w / w))), interpolation=cv2.INTER_AREA)


def to_png_b64(bgr: np.ndarray, max_w: int = 1280) -> str:
    """PNG with the fastest compression. PNG because the server's vision helper labels every frame as PNG."""
    img = downscale(bgr, max_w)
    ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    return base64.b64encode(buf.tobytes()).decode() if ok else ""


# --------------------------------------------------------------------------------------- backends
class _DxcamBackend:
    name = "dxcam"

    def __init__(self) -> None:
        import dxcam
        self._cam = dxcam.create(output_color="BGR")
        if self._cam is None:
            raise RuntimeError("dxcam could not open the display")

    def grab(self, rect: Rect) -> Optional[np.ndarray]:
        """None means the screen has not changed since the last grab."""
        return self._cam.grab(region=(rect.left, rect.top, rect.left + rect.width, rect.top + rect.height))

    def close(self) -> None:
        try:
            self._cam.release()
        except Exception:
            pass


class _MssBackend:
    name = "mss"

    def __init__(self) -> None:
        import mss
        self._sct = getattr(mss, "MSS", None)() if hasattr(mss, "MSS") else mss.mss()

    def grab(self, rect: Rect) -> Optional[np.ndarray]:
        shot = self._sct.grab({"left": rect.left, "top": rect.top, "width": rect.width, "height": rect.height})
        return np.ascontiguousarray(np.asarray(shot)[:, :, :3])

    def close(self) -> None:
        try:
            self._sct.close()
        except Exception:
            pass


class AutoBackend:
    """dxcam when it can serve the window (primary monitor, fully on screen), mss otherwise. A backend that
    throws is retired for the session and the other carries on."""

    def __init__(self, factories: Optional[list] = None) -> None:
        self._factories = list(factories) if factories is not None else [_DxcamBackend, _MssBackend]
        self._live: dict = {}
        self._dead: set = set()
        self.name = ""
        self.last_error = ""

    def _get(self, factory):
        if factory in self._dead:
            return None
        if factory not in self._live:
            try:
                self._live[factory] = factory()
            except Exception as exc:
                self._dead.add(factory)
                self.last_error = f"{getattr(factory, 'name', factory.__name__)}: {type(exc).__name__}: {exc}"
                return None
        return self._live[factory]

    def grab(self, rect: Rect) -> Optional[np.ndarray]:
        sw, sh = screen_size()
        for factory in self._factories:
            if getattr(factory, "name", "") == "dxcam" and not rect.within(sw, sh):
                continue
            backend = self._get(factory)
            if backend is None:
                continue
            try:
                frame = backend.grab(rect)
                self.name = backend.name
                return frame
            except Exception as exc:
                self._dead.add(factory)
                self.last_error = f"{backend.name}: {type(exc).__name__}: {exc}"
        raise RuntimeError(self.last_error or "no screen capture backend is available (pip install mss dxcam)")

    def close(self) -> None:
        for backend in self._live.values():
            backend.close()
        self._live.clear()


# --------------------------------------------------------------------------------------- engine
class CaptureEngine:
    """Owns the capture thread. Ask for it with hold(name) and give it back with release(name); it runs while
    anyone holds it and stops itself when the last holder lets go."""

    def __init__(self, cfg: Optional[dict] = None, backend_factory: Optional[Callable] = None,
                 resolver: Optional[Callable] = None) -> None:
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self._backend_factory = backend_factory or AutoBackend
        self._resolver = resolver or resolve_target
        self._holders: set = set()
        self._subs: list = []
        self._lock = threading.Lock()
        self._ring: deque = deque(maxlen=int(self.cfg["ring_seconds"] / RING_STEP_S) + 1)
        self._latest: Optional[Frame] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._seq = 0
        self._target: Optional[Target] = None
        self.gov = FpsGovernor(self.cfg["ceiling_fps"], self.cfg["floor_fps"], self.cfg["idle_fps"],
                               self.cfg["idle_after_s"], self.cfg["cpu_budget_cores"])
        self.stats: dict = {"backend": "", "fps": 0.0, "target_fps": 0.0, "size": (0, 0), "title": "",
                            "cpu_cores": 0.0, "error": "", "frames": 0}

    # ----- lifecycle
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def hold(self, name: str) -> None:
        with self._lock:
            self._holders.add(name)
        if not self.running():
            if cv2 is None:
                self.stats["error"] = "opencv is missing (pip install opencv-python-headless)"
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="jarvis-capture", daemon=True)
            self._thread.start()

    def release(self, name: str) -> None:
        with self._lock:
            self._holders.discard(name)
            idle = not self._holders
        if idle:
            self.stop()

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)
        self._thread = None
        with self._lock:
            self._holders.clear()
            self._latest = None
            self._ring.clear()

    # ----- consumers
    def subscribe(self, fn: Callable[[Frame], None]) -> None:
        """fn runs on the capture thread for every frame. Keep it fast; its time counts against the fps."""
        with self._lock:
            if fn not in self._subs:
                self._subs.append(fn)

    def unsubscribe(self, fn: Callable) -> None:
        with self._lock:
            if fn in self._subs:
                self._subs.remove(fn)

    def latest(self) -> Optional[Frame]:
        return self._latest

    def recent(self, seconds: float = 6.0) -> list:
        """Ring frames from the last `seconds`, oldest first."""
        cutoff = time.monotonic() - seconds
        with self._lock:
            return [f for f in self._ring if f.ts >= cutoff]

    def wait_for_frame(self, timeout: float = 1.5) -> Optional[Frame]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self._latest is not None:
                return self._latest
            time.sleep(0.02)
        return self._latest

    def target(self) -> Optional[Target]:
        return self._target

    def wake(self) -> None:
        self.gov.wake()

    # ----- the loop
    def _resolve(self) -> Optional[Target]:
        try:
            t = self._resolver(self.cfg["window_hints"], os.getpid())
        except Exception:
            t = None
        return t if t and t.rect.usable() else None

    def _run(self) -> None:
        backend = self._backend_factory()
        prev_thumb: Optional[np.ndarray] = None
        last_resolve = last_ring = 0.0
        loop_start = time.perf_counter()
        cpu_mark, wall_mark = time.process_time(), time.perf_counter()
        fps_count, fps_mark = 0, time.perf_counter()
        moved_flag = True
        analysis_w = int(self.cfg["analysis_width"])
        try:
            while not self._stop.is_set():
                t0 = time.perf_counter()
                dt = t0 - loop_start
                loop_start = t0
                now = time.monotonic()
                if self._target is None or now - last_resolve > 1.0:
                    self._target, last_resolve = self._resolve(), now
                    if self._target:
                        self.stats["title"] = self._target.title
                if self._target is None:
                    self._stop.wait(0.25)
                    continue
                try:
                    raw = backend.grab(self._target.rect)
                    self.stats["error"] = ""
                except Exception as exc:
                    self.stats["error"] = f"{type(exc).__name__}: {exc}"
                    self._stop.wait(0.5)
                    continue
                self.stats["backend"] = getattr(backend, "name", "")
                if raw is None:                                           # screen did not change
                    moved_flag, delta, frame = False, 0.0, self._latest
                    if frame is None:
                        self._stop.wait(0.01)
                        continue
                    with self._lock:
                        subs = list(self._subs)
                    still = Frame(self._seq + 1, now, frame.bgr, frame.thumb, False, 0.0, frame.source_size)
                    self._seq += 1
                    self._latest = still
                else:
                    small = downscale(raw, analysis_w)
                    thumb = thumb_of(small)
                    delta = thumb_delta(thumb, prev_thumb) if prev_thumb is not None else 1.0
                    moved_flag = delta >= self.cfg["change_threshold"]
                    prev_thumb = thumb
                    self._seq += 1
                    still = Frame(self._seq, now, small, thumb, moved_flag, delta,
                                  (int(raw.shape[1]), int(raw.shape[0])))
                    self._latest = still
                    self.stats["size"] = still.source_size
                    if now - last_ring >= RING_STEP_S:
                        last_ring = now
                        with self._lock:
                            self._ring.append(still)
                    with self._lock:
                        subs = list(self._subs)
                for fn in subs:
                    try:
                        fn(still)
                    except Exception as exc:                              # one bad subscriber never stops capture
                        self.stats["error"] = f"subscriber {type(exc).__name__}: {exc}"
                self.stats["frames"] += 1
                fps_count += 1
                busy = time.perf_counter() - t0
                wall = time.perf_counter()
                cores = 0.0
                if wall - wall_mark >= 1.0:
                    cores = (time.process_time() - cpu_mark) / (wall - wall_mark)
                    cpu_mark, wall_mark = time.process_time(), wall
                    self.stats["cpu_cores"] = round(cores, 2)
                if wall - fps_mark >= 1.0:
                    self.stats["fps"] = round(fps_count / (wall - fps_mark), 1)
                    fps_count, fps_mark = 0, wall
                target = self.gov.update(busy, max(dt, 1e-4), moved_flag, self.stats["cpu_cores"])
                self.stats["target_fps"] = round(target, 1)
                spare = 1.0 / target - (time.perf_counter() - t0)
                if spare > 0:
                    self._stop.wait(spare)
        finally:
            try:
                backend.close()
            except Exception:
                pass
