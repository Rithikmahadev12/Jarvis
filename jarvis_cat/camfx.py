"""The camera effect graph: capture in, layers out, then straight to the virtual cam.

Every effect is an ordered pass over the same frame. A pass never changes the frame
shape, so the output is always the camera's resolution and Teams never gets a
resize mid-call. Nothing here holds state past an effect's own window: when the
armour's window closes, the next frame is the plain camera again.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import camfx_assets as assets
from .camfx_triggers import ArmStore

# pose indices (MediaPipe order: nose, shoulders, elbows, wrists, hips)
NOSE, LS, RS, LE, RE, LW, RW, LH, RH = 0, 11, 12, 13, 14, 15, 16, 23, 24
MIN_VIS = 0.35


@dataclass
class Ctx:
    """What a pass may read. Filled fresh every frame."""
    now: float = 0.0
    landmarks: dict = field(default_factory=dict)
    box: Optional[tuple] = None
    rule: object = None
    progress: float = 0.0        # 0..1 through the effect's own window
    snap_hand: str = "right"

    def pt(self, idx: int, w: int, h: int) -> Optional[tuple]:
        item = self.landmarks.get(idx)
        if item is None:
            return None
        x, y = float(item[0]), float(item[1])
        vis = float(item[2]) if len(item) > 2 else 1.0
        if vis < MIN_VIS:
            return None
        return (int(x * w), int(y * h))

    def span(self, w: int, h: int) -> float:
        """Shoulder width in pixels, the size unit every plate is scaled by."""
        a, b = self.pt(LS, w, h), self.pt(RS, w, h)
        if a and b:
            return max(40.0, math.dist(a, b))
        return max(80.0, h * 0.34)


def _pil(frame: np.ndarray) -> Image.Image:
    return Image.fromarray(frame[:, :, ::-1]).convert("RGBA")


def _np(img: Image.Image, like: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(np.asarray(img.convert("RGB"))[:, :, ::-1].astype(like.dtype))


def _paste(frame: np.ndarray, plate: Image.Image, at: tuple, scale: float = 1.0,
           alpha: float = 1.0, angle: float = 0.0) -> None:
    """Alpha-composite a plate onto the frame in place. Clipped, never resized."""
    if alpha <= 0.01:
        return
    h, w = frame.shape[:2]
    pw, ph = max(2, int(plate.width * scale)), max(2, int(plate.height * scale))
    piece = plate.resize((pw, ph), Image.Resampling.LANCZOS)
    if angle:
        piece = piece.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    if alpha < 1.0:
        piece.putalpha(piece.getchannel("A").point(lambda v: int(v * alpha)))
    x, y = int(at[0] - piece.width / 2), int(at[1] - piece.height / 2)
    canvas = _pil(frame)
    if 0 <= x and 0 <= y and x + piece.width <= w and y + piece.height <= h:
        canvas.alpha_composite(piece, (x, y))
    else:
        canvas.paste(piece, (x, y), piece)
    frame[:] = _np(canvas, frame)


class Pass:
    name = "pass"

    def apply(self, frame: np.ndarray, ctx: Ctx) -> np.ndarray:      # pragma: no cover - interface
        return frame


class ArmourPass(Pass):
    """Suit plates bound to shoulder, elbow and wrist landmarks, drawn in depth order."""

    name = "armour"

    def __init__(self) -> None:
        self.helmet = assets.plate("helmet")
        self.chest = assets.plate("chest")
        self.arm = assets.plate("arm")

    def apply(self, frame: np.ndarray, ctx: Ctx) -> np.ndarray:
        h, w = frame.shape[:2]
        k = ctx.progress
        alpha = min(1.0, k / 0.18) * (1.0 - max(0.0, (k - 0.86) / 0.14))
        if alpha <= 0.02:
            return frame
        unit = ctx.span(w, h)
        lsh, rsh = ctx.pt(LS, w, h), ctx.pt(RS, w, h)
        if lsh and rsh:
            _paste(frame, self.chest, ((lsh[0] + rsh[0]) // 2, (lsh[1] + rsh[1]) // 2),
                   unit / 190.0 * 1.15, alpha)
        for shoulder in (lsh, rsh):
            if shoulder:
                _paste(frame, self.helmet, (shoulder[0], shoulder[1] - unit * 0.14), unit / 300.0, alpha * 0.98)
        for (s, e, wr) in ((LS, LE, LW), (RS, RE, RW)):
            a, b, c = ctx.pt(s, w, h), ctx.pt(e, w, h), ctx.pt(wr, w, h)
            for p0, p1, sc in ((a, b, 0.62), (b, c, 0.5)):
                if p0 and p1:
                    ang = -math.degrees(math.atan2(p1[1] - p0[1], p1[0] - p0[0])) - 90.0
                    dist = max(30.0, math.dist(p0, p1))
                    _paste(frame, self.arm, ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2),
                           dist / 250.0 * sc, alpha * 0.92, ang)
        nose = ctx.pt(NOSE, w, h)
        if nose:
            _paste(frame, self.helmet, (nose[0], int(nose[1] - unit * 0.34)), unit / 210.0, alpha)
        return frame


class GauntletPass(Pass):
    """The gauntlet, on the snapping hand only, lit a beat before the snap."""

    name = "gauntlet"

    def __init__(self) -> None:
        self.plate = assets.plate("gauntlet")

    def apply(self, frame: np.ndarray, ctx: Ctx) -> np.ndarray:
        h, w = frame.shape[:2]
        k = ctx.progress
        alpha = min(1.0, k / 0.15) * (1.0 - max(0.0, (k - 0.88) / 0.12))
        if alpha <= 0.02:
            return frame
        wrist = ctx.pt(RW if ctx.snap_hand == "right" else LW, w, h)
        if not wrist:
            return frame
        unit = ctx.span(w, h)
        pulse = 0.88 + 0.12 * math.sin(ctx.now * 22.0)
        _paste(frame, self.plate, wrist, unit / 130.0, alpha * pulse)
        if k > 0.55:
            layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            d = ImageDraw.Draw(layer)
            r = int(unit * 0.55 * (1 + (k - 0.55)))
            d.ellipse((wrist[0] - r, wrist[1] - r, wrist[0] + r, wrist[1] + r),
                      fill=(255, 214, 140, int(90 * (1 - k))))
            frame[:] = _np(Image.alpha_composite(_pil(frame), layer.filter(ImageFilter.GaussianBlur(18))), frame)
        return frame


class SnapBurstPass(Pass):
    """The crack itself: a hot core, an expanding ring and the first dust, at the wrist."""

    name = "burst"

    def apply(self, frame: np.ndarray, ctx: Ctx) -> np.ndarray:
        h, w = frame.shape[:2]
        hit = max(0.0, 1.0 - abs(ctx.progress - 0.42) / 0.14)
        if hit <= 0.02:
            return frame
        wrist = ctx.pt(RW if ctx.snap_hand == "right" else LW, w, h) or (w // 2, h // 2)
        unit = ctx.span(w, h)
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        core = int(unit * 0.10 * (1.4 - hit * 0.4))
        d.ellipse((wrist[0] - core, wrist[1] - core, wrist[0] + core, wrist[1] + core),
                  fill=(255, 250, 232, int(235 * hit)))
        ring = int(unit * (0.25 + 1.5 * (1 - hit)))
        d.ellipse((wrist[0] - ring, wrist[1] - ring, wrist[0] + ring, wrist[1] + ring),
                  outline=(255, 226, 160, int(190 * hit)), width=max(2, int(unit * 0.02)))
        for i in range(14):
            ang = i * (2 * math.pi / 14) + ctx.now
            rr = unit * (0.2 + 0.9 * (1 - hit))
            pr = max(1.0, unit * 0.02)
            x, y = wrist[0] + rr * math.cos(ang), wrist[1] + rr * math.sin(ang)
            d.ellipse((x - pr, y - pr, x + pr, y + pr), fill=(255, 196, 120, int(170 * hit)))
        frame[:] = _np(Image.alpha_composite(Image.alpha_composite(_pil(frame), layer.filter(ImageFilter.GaussianBlur(6))), layer), frame)
        flash = hit * 0.30
        if flash > 0.01:
            frame[:] = np.clip(frame.astype(np.float32) * (1 + flash) + 26 * flash, 0, 255).astype(frame.dtype)
        return frame


class RegionPlatePass(Pass):
    """Whatever region is in `ctx.box` becomes `ctx.rule.subject`, held for the window."""

    name = "region"

    def apply(self, frame: np.ndarray, ctx: Ctx) -> np.ndarray:
        if not ctx.box or ctx.progress > 0.97:
            return frame
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = [int(v) for v in ctx.box]
        x0, x1 = sorted((max(0, x0), min(w - 1, x1)))
        y0, y1 = sorted((max(0, y0), min(h - 1, y1)))
        if x1 - x0 < 24 or y1 - y0 < 24:
            return frame
        place = getattr(ctx.rule, "subject", "") or "the bahamas"
        piece = assets.place_plate(place, (x1 - x0, y1 - y0)).convert("RGBA")
        born = min(1.0, ctx.progress / 0.12)
        piece.putalpha(int(255 * born))
        canvas = _pil(frame)
        canvas.paste(piece, (x0, y0), piece)
        ImageDraw.Draw(canvas).rectangle((x0, y0, x1, y1), outline=(0, 226, 255, int(230 * born)),
                                         width=max(2, w // 320))
        return _np(canvas, frame)


class Graph:
    """Passes in order, with a shape guard on every one of them."""

    def __init__(self) -> None:
        self.passes: list = [RegionPlatePass(), GauntletPass(), ArmourPass(), SnapBurstPass()]
        self.errors: list = []

    def run(self, frame: np.ndarray, ctx: Ctx) -> np.ndarray:
        target = frame.shape
        for p in self.passes:
            try:
                out = p.apply(frame, ctx)
                if isinstance(out, np.ndarray) and out.shape != target:
                    out = np.ascontiguousarray(np.asarray(Image.fromarray(out).resize(target[1::-1])))
                frame = out
            except Exception as exc:                    # one bad pass never kills the call
                key = f"{p.name}: {type(exc).__name__}"
                if key not in self.errors:
                    self.errors.append(key)
        return np.ascontiguousarray(frame.astype(np.uint8, copy=False))


class Capture:
    """Camera frames in, at a fixed size, with or without a camera attached."""

    def __init__(self, index: int = 0, size: tuple = (1280, 720), fps: int = 30) -> None:
        self.index, self.size, self.fps = index, size, fps
        self._cap = None
        self._synth = 0

    def open(self) -> tuple:
        try:
            import cv2
        except Exception:
            return False, "opencv is not installed"
        cap = cv2.VideoCapture(self.index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap = cv2.VideoCapture(self.index)
        if not cap.isOpened():
            return False, f"camera {self.index} did not open"
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.size[0])
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.size[1])
        cap.set(cv2.CAP_PROP_FPS, self.fps)
        self._cap = cap
        return True, "camera open"

    def read(self) -> np.ndarray:
        if self._cap is None:
            return self.synthetic()
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return self.synthetic()
        if frame.shape[1::-1] != self.size:
            frame = np.ascontiguousarray(np.asarray(Image.fromarray(frame).resize(self.size)))
        return frame

    def synthetic(self) -> np.ndarray:
        """A moving gradient with a fake body, so the graph can be proven with no hardware."""
        w, h = self.size
        self._synth += 1
        y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
        frame = np.dstack([
            np.broadcast_to((30 + 50 * y).astype(np.uint8), (h, w)),
            np.broadcast_to((40 + 60 * y).astype(np.uint8), (h, w)),
            np.broadcast_to((70 + 40 * y).astype(np.uint8), (h, w)),
        ])
        cx = int(w * 0.5 + 40 * math.sin(self._synth / 18.0))
        frame[int(h * 0.25):int(h * 0.75), cx - 70:cx + 70] = (110, 96, 88)
        return frame

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None


class CamFX:
    """Owns the capture loop, the graph, the arm store and the virtual cam.

    States, in order: idle (raw pass-through) -> armed (still raw) -> firing (effect)
    -> idle. The store's clock decides every transition; nothing waits on a person.
    """

    def __init__(self, store: Optional[ArmStore] = None, cfg: Optional[dict] = None) -> None:
        cfg = cfg or {}
        self.store = store or ArmStore()
        self.cfg = cfg
        self.size = tuple(cfg.get("size") or (1280, 720))
        self.fps = int(cfg.get("fps") or 30)
        self.preview = bool(cfg.get("preview", True))
        self.capture = Capture(int(cfg.get("camera") or 0), self.size, self.fps)
        self.vcam = None
        self.graph = Graph()
        self.ctx = Ctx()
        self.landmarks: dict = {}
        self.hand: Optional[tuple] = None
        self.box: Optional[tuple] = None
        self.running = False
        self.frames = 0
        self.tracker = None
        self.on_box = None            # set by the service: a closed box, in pixels
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.last_error = ""

    # -- lifecycle ------------------------------------------------------
    def start(self) -> tuple:
        from .vcam import VirtualCam
        ok, why = self.capture.open()
        if not ok:
            self.last_error = why
            return False, why
        self.vcam = VirtualCam(self.size[0], self.size[1], self.fps)
        ok, why = self.vcam.open()
        if not ok:
            self.capture.close()
            self.last_error = why
            return False, why
        from .pose_track import TrackRunner
        self.tracker = TrackRunner(self)
        if not self.tracker.start():
            self.tracker = None       # armour and boxes need it; the graph still runs without
        self.running = True
        self._thread = threading.Thread(target=self._loop, name="camfx", daemon=True)
        self._thread.start()
        return True, why

    def stop(self) -> None:
        self.running = False
        if self.tracker:
            self.tracker.stop()
            self.tracker = None
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self.vcam:
            self.vcam.close()
            self.vcam = None
        self.capture.close()

    def set_landmarks(self, points: dict) -> None:
        with self._lock:
            self.landmarks = points or {}

    def set_hand(self, point: Optional[tuple]) -> None:
        with self._lock:
            self.hand = point

    def set_box(self, box: Optional[tuple]) -> None:
        with self._lock:
            self.box = box

    # -- the loop -------------------------------------------------------
    def _loop(self) -> None:
        grace = object()
        while self.running:
            frame = self.capture.read()
            now = time.monotonic()
            if self.tracker:
                self.tracker.step(frame)
            with self._lock:
                self.ctx.landmarks = self.landmarks
                self.ctx.box = self.box
            self.ctx.now = now
            self.render(frame, now)
            self.frames += 1
            if self.preview:
                self._preview(frame)

    def render(self, frame: np.ndarray, now: Optional[float] = None) -> np.ndarray:
        """Apply every armed effect to one frame, then push it. Pure enough to test."""
        now = time.monotonic() if now is None else now
        active = self.store.burst(now)
        if not active:
            self.ctx.progress = 0.0
            self.ctx.rule = None
            self.store.tick(now)
            self.ctx.now = now
            return frame                      # clean pass-through, no work at all
        rule = active[0]
        life = max(0.05, rule.effect_s)
        self.ctx.rule = rule
        self.ctx.progress = max(0.0, min(1.0, (now - rule.fired_at) / life))
        out = self.graph.run(frame, self.ctx)
        if self.vcam:
            self.vcam.send(out)
        self.store.tick(now)
        return out

    def deliver_box(self, norm_box) -> None:
        """A box closed by the pen, normalized: keep it as pixels and hand it to the service."""
        if not norm_box:
            return
        w, h = self.size
        x0, y0, x1, y1 = norm_box
        box = (int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h))
        self.set_box(box)
        if self.on_box:
            try:
                self.on_box(box)
            except Exception:
                pass

    def fire(self, trigger: str, confidence: float = 1.0, minimum: float = 0.0,
             now: Optional[float] = None) -> Optional[object]:
        rule = self.store.fire(trigger, time.monotonic() if now is None else now, minimum, confidence)
        if rule:
            self.ctx.snap_hand = "right"
        return rule

    def status(self) -> str:
        if not self.running:
            return self.last_error or "camera effects are off"
        return self.store.describe()

    # -- optional local preview -----------------------------------------
    def _preview(self, frame: np.ndarray) -> None:
        try:
            import cv2
        except Exception:
            return
        try:
            cv2.imshow("Jarvis camfx", cv2.resize(frame, (640, 360)))
            cv2.waitKey(1)
        except Exception:
            self.preview = False
