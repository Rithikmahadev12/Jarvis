"""Reference stills for the camera effects, cached once and keyed into usable plates.

The point is that the armour is built from real photographs of the suit and the
gauntlet, not from an idea of them. Stills come from Wikimedia Commons through its
permanent Special:FilePath redirects, so the URLs do not rot; each one is fetched
exactly once into LOCALAPPDATA and then reused offline. If a fetch fails the plate
graph falls back to a drawn plate, so nothing ever blocks a render.
"""

from __future__ import annotations

import io
import json
import math
import os
import random
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageFilter, ImageOps

UA = "jarvis-cat-camfx/1.0"
TIMEOUT = 9.0
OFFLINE = bool(os.environ.get("JARVIS_CAMFX_OFFLINE"))     # set by the tests; draws instead of fetching

# name -> (Commons file, crop as fractions of the source, background corner to key out)
REFS: dict[str, tuple] = {
    "helmet": ("Iron_Man_armor_helmet.jpg", (0.06, 0.02, 0.94, 0.86), "tl"),
    "chest": ("Iron_Man_Mark_III_chest.jpg", (0.10, 0.06, 0.90, 0.82), "tl"),
    "arm": ("Iron_Man_arm.jpg", (0.08, 0.05, 0.92, 0.90), "tl"),
    "gauntlet": ("Infinity_Gauntlet.jpg", (0.12, 0.04, 0.88, 0.90), "tr"),
}

_cache_dir: Optional[Path] = None
_mem: dict = {}
_lock = threading.Lock()


def cache_dir() -> Path:
    global _cache_dir
    if _cache_dir is None:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        _cache_dir = base / "jarvis-cat" / "camfx"
        _cache_dir.mkdir(parents=True, exist_ok=True)
    return _cache_dir


def _url(commons_file: str) -> str:
    return "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(commons_file) + "?width=900"


def fetch(name: str) -> Optional[Path]:
    """Download one reference still into the cache. Returns the path, or None."""
    target = cache_dir() / f"{name}.jpg"
    if target.exists() and target.stat().st_size > 2048:
        return target
    spec = REFS.get(name)
    if not spec or OFFLINE:
        return None
    req = urllib.request.Request(_url(spec[0]), headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            blob = resp.read(4_000_000)
        Image.open(io.BytesIO(blob)).convert("RGB").save(target, quality=88)
        return target
    except Exception:
        return None


def warm(names: Optional[list] = None, progress: Optional[Callable] = None) -> dict:
    """Fetch every reference once. Safe to call when offline; reports per name."""
    out: dict = {}
    for name in (names or list(REFS)):
        ok = fetch(name) is not None
        out[name] = ok
        if progress:
            progress(name, ok)
    return out


def _own(name: str) -> Optional[Image.Image]:
    """A hand-dropped plate: %LOCALAPPDATA%\\jarvis-cat\\camfx\\helmet.png (or .jpg)."""
    for suffix in (".png", ".jpg"):
        candidate = cache_dir() / (name + suffix)
        if candidate.exists() and candidate.stat().st_size > 1024:
            try:
                img = Image.open(candidate).convert("RGBA")
                if img.getchannel("A").getextrema()[0] == 255:      # no alpha: key it off flat colour
                    img = _key(img.convert("RGB"), "tl")
                return img
            except Exception:
                continue
    return None


def _key(img: Image.Image, corner: str, tol: int = 46) -> Image.Image:
    """Knock the studio background out of a still so the plate sits on real footage."""
    img = img.convert("RGB")
    w, h = img.size
    px = img.load()
    sx, sy = {"tl": (2, 2), "tr": (w - 3, 2), "bl": (2, h - 3), "br": (w - 3, h - 3)}[corner]
    ref = px[sx, sy]
    mask = Image.new("L", (w, h), 255)
    mp = mask.load()
    for y in range(h):
        for x in range(0, w, 2):
            r, g, b = px[x, y]
            if abs(r - ref[0]) + abs(g - ref[1]) + abs(b - ref[2]) < tol:
                mp[x, y] = 0
                if x + 1 < w:
                    mp[x + 1, y] = 0
    mask = mask.filter(ImageFilter.MedianFilter(5)).filter(ImageFilter.GaussianBlur(0.6))
    out = img.convert("RGBA")
    out.putalpha(mask)
    box = out.getchannel("A").getbbox() or (0, 0, w, h)
    return out.crop(box)


def _procedural(name: str) -> Image.Image:
    """A drawn plate in the suit's palette, used only when the still cannot be fetched."""
    w, h = (256, 320) if name != "arm" else (140, 320)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    deep, mid, lit = (92, 12, 12, 235), (168, 26, 22, 245), (232, 176, 62, 255)
    d.rounded_rectangle((6, 4, w - 6, h - 4), radius=26, fill=mid, outline=deep, width=4)
    d.rounded_rectangle((22, 26, w - 22, h // 2), radius=18, fill=deep)
    d.rounded_rectangle((int(w * 0.3), int(h * 0.12), int(w * 0.7), int(h * 0.42)), radius=10, fill=lit)
    for i in range(7):
        y = int(h * 0.52) + i * 34
        d.line((14, y, w - 14, y), fill=(60, 60, 68, 200), width=3)
    if name == "helmet":
        d.rounded_rectangle((int(w * 0.2), int(h * 0.3), int(w * 0.8), int(h * 0.52)), radius=12, fill=(180, 240, 255, 240))
    if name == "gauntlet":
        for i, colour in enumerate([(120, 90, 240), (90, 200, 255), (255, 90, 60),
                                    (255, 200, 70), (150, 255, 160), (255, 130, 200)]):
            cx = int(w * 0.5) + int(56 * math.cos(i * 1.05))
            cy = int(h * 0.38) + int(56 * math.sin(i * 1.05))
            d.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), fill=colour + (255,))
    return img.filter(ImageFilter.SMOOTH)


def plate(name: str, size: Optional[tuple] = None) -> Image.Image:
    """A keyed RGBA plate for the effect. Always returns something."""
    with _lock:
        cached = _mem.get(name)
    if cached is not None:
        return cached.resize(size) if size else cached
    spec = REFS.get(name)
    img: Optional[Image.Image] = None
    mine = _own(name)                     # your own cut-out beats the fetched still
    if mine is not None:
        with _lock:
            _mem[name] = mine
        return mine.resize(size) if size else mine
    path = fetch(name) if spec else None
    if path is not None and spec:
        try:
            src = ImageOps.exif_transpose(Image.open(path).convert("RGB"))
            w, h = src.size
            crop = tuple(int(v * (w if i % 2 == 0 else h)) for i, v in enumerate(spec[1]))
            img = _key(src.crop(crop), spec[2])
        except Exception:
            img = None
    if img is None:
        img = _procedural(name)
    with _lock:
        _mem[name] = img
    return img.resize(size) if size else img


def place_plate(place: str, size: tuple = (480, 270)) -> Image.Image:
    """A photo plate of a named place, via Wikipedia's own thumbnail, else a drawn card."""
    key = "place_" + "".join(c for c in (place or "bahamas").lower() if c.isalnum())[:40]
    cached = _mem.get(key)
    if cached is not None:
        return cached.resize(size)
    if OFFLINE:
        img = _drawn_place(place, size)
        _mem[key] = img
        return img
    slug = urllib.parse.quote((place or "The Bahamas").strip().title().replace(" ", "_"))
    try:
        req = urllib.request.Request("https://en.wikipedia.org/api/rest_v1/page/summary/" + slug,
                                     headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read(400_000).decode("utf-8", "replace"))
        thumb = (data.get("originalimage") or data.get("thumbnail") or {}).get("source")
        if thumb:
            req = urllib.request.Request(thumb, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                img = Image.open(io.BytesIO(resp.read(6_000_000))).convert("RGB")
            img = ImageOps.fit(img, size, method=Image.Resampling.LANCZOS)
            img.save(cache_dir() / (key + ".jpg"), quality=88)
            _mem[key] = img
            return img
    except Exception:
        pass
    fallback = cache_dir() / (key + ".jpg")
    if fallback.exists():
        img = Image.open(fallback).convert("RGB").resize(size)
        _mem[key] = img
        return img
    img = _drawn_place(place, size)
    _mem[key] = img
    return img


def _drawn_place(place: str, size: tuple) -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), (14, 74, 118))
    d = ImageDraw.Draw(img)
    for i in range(h):
        k = i / max(1, h - 1)
        d.line((0, i, w, i), fill=(int(20 + 90 * k), int(110 + 90 * k), int(150 + 60 * k)))
    d.ellipse((-w // 3, int(h * 0.45), w // 2, h + h // 3), fill=(233, 214, 170))
    d.ellipse((int(w * 0.45), int(h * 0.2), w + w // 4, int(h * 0.7)), fill=(226, 206, 160))
    for _ in range(160):
        d.point((random.randrange(w), random.randrange(h)), fill=(255, 255, 255))
    d.text((14, h - 26), (place or "the bahamas").title()[:32], fill=(255, 255, 255))
    return img
