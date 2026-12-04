"""Cues: things on screen that Jarvis can be taught to notice, and what to do when one shows up.

Nothing here knows about any game. "Count every chest I open" is not code in this project. It is a counter
widget plus a cue that YOU taught Jarvis by showing it the thing on screen:

    you:    "count every chest I open"          -> a counter appears (widgetspec)
    you:    "learn it"  (while the cue is up)   -> you drag a box around it on a frozen frame (cuepicker)
    jarvis: remembers that crop, watches every captured frame, and ticks the counter each time it appears.

A cue is plain data. The only thing a cue can do is pick from three detectors and three actions:

  detector  template       the cropped picture you taught it (OpenCV template match, grayscale)
            region_change  the area flashed or changed by more than a threshold
            color          a colour range filled more than a fraction of the area
  fire_on   appear | disappear           (with confirm/release frames and a minimum gap, so noise never counts)
  action    counter (bump a counter by title)  |  say (speak a line)  |  coach (ask the coach a question)

normalize_cue() strips anything else, clamps every number and clips every string, so a cue loaded from disk
or suggested by a model can never run code.
"""

from __future__ import annotations

import base64
import json
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

try:
    import cv2
except ImportError:
    cv2 = None

DETECTORS = ("template", "region_change", "color")
EDGES = ("appear", "disappear")
ACTIONS = ("counter", "say", "coach")
MAX_LABEL, MAX_TEXT, MAX_CROP_CHARS = 40, 200, 400_000
MIN_CROP_PX, MAX_CROP_AREA, MIN_CROP_STD = 14, 0.35, 3.0
NEAR_PAD = 0.5                      # "near" search area: the crop box grown by half its size on every side
DEFAULT_THRESHOLD = 0.80
WIDE_SEARCH_FRACTION = 0.4          # search areas bigger than this share of the frame are matched at half size


def _clip(text, n: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:n]


def _num(value, default: float, lo: float, hi: float) -> float:
    try:
        v = float(value)
        if v != v:
            return default
        return min(max(v, lo), hi)
    except (TypeError, ValueError):
        return default


def _region(value) -> list:
    try:
        x, y, w, h = [float(v) for v in value]
    except (TypeError, ValueError):
        return [0.0, 0.0, 1.0, 1.0]
    x, y = min(max(x, 0.0), 0.99), min(max(y, 0.0), 0.99)
    w, h = min(max(w, 0.01), 1.0 - x), min(max(h, 0.01), 1.0 - y)
    return [round(x, 4), round(y, 4), round(w, 4), round(h, 4)]


def _triple(value, default: list, hi: list) -> list:
    try:
        return [int(min(max(float(v), 0), hi[i])) for i, v in enumerate(list(value)[:3])] if len(value) >= 3 else default
    except (TypeError, ValueError):
        return default


def normalize_cue(spec) -> Optional[dict]:
    """Any dict into a safe cue, or None. Unknown keys dropped, numbers clamped, text clipped."""
    if not isinstance(spec, dict):
        return None
    det = spec.get("detector")
    if not isinstance(det, dict):
        return None
    dtype = str(det.get("type") or "").strip().lower()
    if dtype not in DETECTORS:
        return None
    d: dict = {"type": dtype, "region": _region(det.get("region"))}
    if dtype == "template":
        crop = str(det.get("crop") or "")
        if not crop or len(crop) > MAX_CROP_CHARS or not re.fullmatch(r"[A-Za-z0-9+/=]+", crop):
            return None
        d["crop"] = crop
        d["ref_w"] = int(_num(det.get("ref_w"), 0, 0, 16384))
        if d["ref_w"] < 1:
            return None
        d["threshold"] = round(_num(det.get("threshold"), DEFAULT_THRESHOLD, 0.5, 0.99), 3)
    elif dtype == "region_change":
        d["threshold"] = round(_num(det.get("threshold"), 0.08, 0.005, 0.9), 4)
    else:
        d["hsv_low"] = _triple(det.get("hsv_low") or [], [0, 0, 0], [179, 255, 255])
        d["hsv_high"] = _triple(det.get("hsv_high") or [], [179, 255, 255], [179, 255, 255])
        d["min_fraction"] = round(_num(det.get("min_fraction"), 0.05, 0.001, 1.0), 4)
    act = spec.get("action") if isinstance(spec.get("action"), dict) else {}
    atype = str(act.get("type") or "counter").strip().lower()
    if atype not in ACTIONS:
        atype = "counter"
    a: dict = {"type": atype}
    if atype == "counter":
        a["target"] = _clip(act.get("target"), MAX_LABEL)
        a["delta"] = int(_num(act.get("delta"), 1, -100, 100)) or 1
    elif atype == "say":
        a["text"] = _clip(act.get("text"), MAX_TEXT)
        if not a["text"]:
            return None
    else:
        a["question"] = _clip(act.get("question"), MAX_TEXT) or "What just happened and what should I do next?"
    fire = str(spec.get("fire_on") or "appear").strip().lower()
    cid = re.sub(r"[^a-z0-9]", "", str(spec.get("id") or "").lower())[:16] or uuid.uuid4().hex[:8]
    return {
        "id": cid,
        "label": _clip(spec.get("label"), MAX_LABEL) or "cue",
        "detector": d,
        "fire_on": fire if fire in EDGES else "appear",
        "confirm_frames": int(_num(spec.get("confirm_frames"), 2, 1, 30)),
        "release_frames": int(_num(spec.get("release_frames"), 3, 1, 60)),
        "min_gap_s": round(_num(spec.get("min_gap_s"), 1.5, 0.0, 600.0), 2),
        "action": a,
        "enabled": bool(spec.get("enabled", True)),
    }


# --------------------------------------------------------------------------------------- one frame
class FrameContext:
    """One analysis frame with lazily computed gray/HSV, plus the previous gray frame for change detectors."""

    def __init__(self, bgr: np.ndarray, prev_gray: Optional[np.ndarray] = None) -> None:
        self.bgr = bgr
        self.h, self.w = bgr.shape[:2]
        self.prev_gray = prev_gray
        self._gray = self._hsv = None

    @property
    def gray(self) -> np.ndarray:
        if self._gray is None:
            self._gray = cv2.cvtColor(self.bgr, cv2.COLOR_BGR2GRAY)
        return self._gray

    @property
    def hsv(self) -> np.ndarray:
        if self._hsv is None:
            self._hsv = cv2.cvtColor(self.bgr, cv2.COLOR_BGR2HSV)
        return self._hsv

    def box(self, region: list) -> tuple:
        x, y, w, h = region
        x0, y0 = int(x * self.w), int(y * self.h)
        x1, y1 = max(x0 + 1, int((x + w) * self.w)), max(y0 + 1, int((y + h) * self.h))
        return max(0, x0), max(0, y0), min(self.w, x1), min(self.h, y1)


# --------------------------------------------------------------------------------------- one cue
@dataclass
class CueEvent:
    cue_id: str
    label: str
    action: dict
    score: float


class Cue:
    """A cue plus its little state machine. step() returns True on the frame it fires."""

    def __init__(self, spec: dict) -> None:
        self.spec = spec
        self.hits = self.misses = 0
        self.active = False
        self.last_fire = -1e9
        self.last_score = 0.0
        self._tpl0: Optional[np.ndarray] = None
        self._tpl_cache: dict = {}
        if spec["detector"]["type"] == "template":
            raw = np.frombuffer(base64.b64decode(spec["detector"]["crop"]), np.uint8)
            self._tpl0 = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)

    @property
    def id(self) -> str:
        return self.spec["id"]

    @property
    def label(self) -> str:
        return self.spec["label"]

    def _template_for(self, frame_w: int) -> Optional[np.ndarray]:
        if self._tpl0 is None:
            return None
        factor = round(frame_w / self.spec["detector"]["ref_w"], 3)
        if factor not in self._tpl_cache:
            if abs(factor - 1.0) < 0.02:
                tpl = self._tpl0
            else:
                tpl = cv2.resize(self._tpl0, None, fx=factor, fy=factor,
                                 interpolation=cv2.INTER_AREA if factor < 1 else cv2.INTER_LINEAR)
            self._tpl_cache[factor] = tpl if min(tpl.shape[:2]) >= 6 else None
        return self._tpl_cache[factor]

    def score(self, ctx: FrameContext) -> tuple:
        """(strength 0..1, present?)"""
        d = self.spec["detector"]
        x0, y0, x1, y1 = ctx.box(d["region"])
        if d["type"] == "template":
            tpl = self._template_for(ctx.w)
            roi = ctx.gray[y0:y1, x0:x1]
            if tpl is None or roi.shape[0] < tpl.shape[0] or roi.shape[1] < tpl.shape[1]:
                return 0.0, False
            if roi.size > WIDE_SEARCH_FRACTION * ctx.w * ctx.h and min(tpl.shape[:2]) >= 24:
                roi = cv2.resize(roi, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)     # whole-screen search
                tpl = cv2.resize(tpl, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)     # at half size: ~4x faster
            res = np.nan_to_num(cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED), nan=0.0, posinf=0.0, neginf=0.0)
            s = max(0.0, float(res.max()))
            return s, s >= d["threshold"]
        if d["type"] == "region_change":
            if ctx.prev_gray is None or ctx.prev_gray.shape != ctx.gray.shape:
                return 0.0, False
            diff = cv2.absdiff(ctx.gray[y0:y1, x0:x1], ctx.prev_gray[y0:y1, x0:x1])
            s = float(diff.mean()) / 255.0
            return s, s >= d["threshold"]
        mask = cv2.inRange(ctx.hsv[y0:y1, x0:x1], np.array(d["hsv_low"], np.uint8), np.array(d["hsv_high"], np.uint8))
        s = float(np.count_nonzero(mask)) / max(1, mask.size)
        return s, s >= d["min_fraction"]

    def step(self, ctx: FrameContext, now: float) -> bool:
        if not self.spec["enabled"]:
            return False
        s, present = self.score(ctx)
        self.last_score = s
        if present:
            self.hits, self.misses = self.hits + 1, 0
        else:
            self.hits, self.misses = 0, self.misses + 1
        edge = None
        if not self.active and self.hits >= self.spec["confirm_frames"]:
            self.active, edge = True, "appear"
        elif self.active and self.misses >= self.spec["release_frames"]:
            self.active, edge = False, "disappear"
        if edge == self.spec["fire_on"] and now - self.last_fire >= self.spec["min_gap_s"]:
            self.last_fire = now
            return True
        return False


class CueSet:
    """All the cues, run together against each frame. Runs on the capture thread, so it stays cheap."""

    def __init__(self) -> None:
        self.cues: dict = {}
        self._prev_gray: Optional[np.ndarray] = None

    def add(self, spec: dict) -> Optional[Cue]:
        clean = normalize_cue(spec)
        if not clean:
            return None
        cue = Cue(clean)
        if cue.spec["detector"]["type"] == "template" and cue._tpl0 is None:
            return None
        self.cues[cue.id] = cue
        return cue

    def remove(self, hint: str = "") -> int:
        """Remove cues whose label matches the hint ('all' or empty removes every one)."""
        h = re.sub(r"[^a-z0-9 ]", "", (hint or "").lower()).strip()
        doomed = [cid for cid, c in self.cues.items()
                  if h in ("", "all", "every one", "everything") or h in c.label.lower() or c.label.lower() in h]
        for cid in doomed:
            del self.cues[cid]
        return len(doomed)

    def __len__(self) -> int:
        return len(self.cues)

    def specs(self) -> list:
        return [c.spec for c in self.cues.values()]

    def on_frame(self, bgr: np.ndarray, now: float) -> list:
        if not self.cues:
            return []
        ctx = FrameContext(bgr, self._prev_gray)
        events = []
        for cue in list(self.cues.values()):
            if cue.step(ctx, now):
                events.append(CueEvent(cue.id, cue.label, dict(cue.spec["action"]), cue.last_score))
        self._prev_gray = ctx.gray
        return events


# --------------------------------------------------------------------------------------- teaching
def learn_template(frame_bgr: np.ndarray, box_px: tuple, label: str = "", anywhere: bool = False,
                   action: Optional[dict] = None, fire_on: str = "appear") -> tuple:
    """Turn a box the user drew on a frame into a cue. Returns (cue spec or None, plain-English message)."""
    h, w = frame_bgr.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in box_px]
    x0, x1, y0, y1 = max(0, min(x0, x1)), min(w, max(x0, x1)), max(0, min(y0, y1)), min(h, max(y0, y1))
    if x1 - x0 < MIN_CROP_PX or y1 - y0 < MIN_CROP_PX:
        return None, "That box is too small to recognise. Drag around the whole thing."
    if (x1 - x0) * (y1 - y0) > MAX_CROP_AREA * w * h:
        return None, "That box covers too much of the screen. Draw it tight around just the cue."
    crop = frame_bgr[y0:y1, x0:x1]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    if float(gray.std()) < MIN_CROP_STD:
        return None, "That spot is too plain to recognise. Pick a part with text or an icon in it."
    ok, buf = cv2.imencode(".png", crop)
    if not ok:
        return None, "I couldn't save that crop."
    if anywhere:
        region = [0.0, 0.0, 1.0, 1.0]
    else:
        bw, bh = (x1 - x0) / w, (y1 - y0) / h
        rx, ry = max(0.0, x0 / w - bw * NEAR_PAD), max(0.0, y0 / h - bh * NEAR_PAD)
        region = [rx, ry, min(1.0 - rx, bw * (1 + 2 * NEAR_PAD)), min(1.0 - ry, bh * (1 + 2 * NEAR_PAD))]
    spec = normalize_cue({
        "label": label or "cue",
        "detector": {"type": "template", "crop": base64.b64encode(buf.tobytes()).decode(), "ref_w": w,
                     "region": region, "threshold": DEFAULT_THRESHOLD},
        "fire_on": fire_on,
        "action": action or {"type": "counter", "target": label or "", "delta": 1},
    })
    if not spec:
        return None, "I couldn't build a cue from that."
    probe = Cue(spec)
    s, _ = probe.score(FrameContext(frame_bgr))
    if s < 0.9:
        return None, "I couldn't lock onto that on the same frame. Try a box with sharper edges."
    return spec, "ok"


# --------------------------------------------------------------------------------------- persistence
class CueStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> list:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [c for c in (normalize_cue(s) for s in (data if isinstance(data, list) else [])) if c]

    def save(self, specs: list) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(specs), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


# --------------------------------------------------------------------------------------- voice commands
_ANYWHERE = re.compile(r"\b(anywhere|whole screen|any where|it moves|wherever)\b")
_LEARN = (
    re.compile(r"^(?:learn|teach\s+yourself|memori[sz]e|remember)\s+(?:it|this|that)(?:\s+one)?(?:\s+(?:as|for)\s+(?:a\s+|an\s+|the\s+)?(?P<label>[a-z0-9' \-]{2,30}?))?$"),
    re.compile(r"^(?:count|track|detect|spot|watch\s+for|log)\s+(?:it|this|that|these)\s+(?:for\s+me\s+)?"
               r"(?:automatically|by\s+yourself|yourself|on\s+your\s+own)$"),
    re.compile(r"^(?:auto[- ]?count|auto[- ]?detect|auto[- ]?track)\s+(?:it|this|that|the\s+(?P<label>[a-z0-9' \-]{2,30}))$"),
    re.compile(r"^(?:that(?:'s| is)|this is)\s+the\s+cue$"),
    re.compile(r"^(?:learn|remember)\s+what\s+(?:a\s+|an\s+|the\s+)?(?P<label>[a-z0-9' \-]{2,30}?)\s+looks\s+like$"),
)
_FORGET = (
    re.compile(r"^(?:forget|remove|delete|clear)\s+(?:the\s+|all\s+|every\s+)?(?P<label>[a-z0-9' \-]*?)\s*(?:cues?|detectors?|auto[- ]?counts?)$"),
    re.compile(r"^stop\s+(?:auto[- ]?count(?:ing)?|auto[- ]?detect(?:ing)?|watching(?:\s+for\s+(?:the\s+|a\s+)?(?P<label>[a-z0-9' \-]{2,30}))?)$"),
)
_LIST = re.compile(r"^(?:what\s+(?:are\s+you|cues\s+are\s+you)\s+watching(?:\s+for)?|list\s+(?:the\s+|my\s+)?cues)$")


def parse_cue_command(text: str) -> Optional[tuple]:
    """('learn', label, anywhere) | ('forget', label) | ('list',) | None. Lead-ins like 'hey jarvis' are stripped."""
    t = re.sub(r"[^a-z0-9' \-]", " ", (text or "").lower())
    t = re.sub(r"^(?:\s*(?:hey|ok|okay|yo)\s+)?(?:jarvis|cat)\b[ ,]*", "", t.strip())
    t = re.sub(r"^(?:please|can you|could you|jarvis)\s+", "", t.strip())
    t = re.sub(r"\s+(?:please|now|for me)$", "", t.strip())
    t = re.sub(r"\s+", " ", t).strip()
    if not t or len(t) > 120:
        return None
    anywhere = bool(_ANYWHERE.search(t))
    t = re.sub(r"\s+(?:anywhere(?: on (?:the )?screen)?|on the whole screen|it moves|wherever it is)$", "", t).strip()
    if _LIST.match(t):
        return ("list",)
    for rx in _FORGET:
        m = rx.match(t)
        if m:
            return ("forget", (m.groupdict().get("label") or "all").strip())
    for rx in _LEARN:
        m = rx.match(t)
        if m:
            return ("learn", (m.groupdict().get("label") or "").strip(), anywhere)
    return None
