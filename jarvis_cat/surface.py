"""
jarvis_cat/surface.py — DPI awareness and antialiased shape drawing for the two
Tk windows (the island and the text bar).

Two problems this exists for:

  * Tk's canvas never antialiases. create_polygon(smooth=True) for a rounded
    corner produces visible stair-steps at any size, and worse on a high-DPI
    screen. Every rounded shape here is drawn into a mask at 4x and downscaled
    with LANCZOS instead.
  * A DPI-unaware process has its whole window bitmap-stretched by Windows at
    125% and above, so everything comes out soft and the layout is the wrong
    physical size. enable_dpi_awareness() runs before any Tk window exists, so
    the window is measured in real pixels.

Transparency stays a colour key (Tk on Windows has no per-pixel alpha), so a
shape is flattened onto the key colour: the antialiased rim blends from the
surface colour down to near-black and reads as a soft edge, which a hard polygon
against a key could never give.

Pillow is used when present. Everything degrades to the old polygon path when it
is not, so a missing dependency is a slightly worse look, not a crash.
"""

from __future__ import annotations

import sys

SUPERSAMPLE = 4
MAX_SCALE = 3.0
KEY = "#010203"          # the transparent colour key; never used in the UI itself

_aware = False
_shapes: dict = {}
_photos: dict = {}


def available() -> bool:
    """True when Pillow can render. Checked once per call site, cheap."""
    try:
        from PIL import Image, ImageChops, ImageDraw  # noqa: F401
        return True
    except Exception:
        return False


# ── DPI ───────────────────────────────────────────────────────────────────────

def enable_dpi_awareness() -> bool:
    """Declare this process DPI-aware so Windows stops stretching the window.

    Must run before the first Tk window exists. Tried in order: per-monitor v2,
    then shcore per-monitor, then the ancient system-wide call. A no-op that
    reports False on anything that is not Windows.
    """
    global _aware
    if _aware:
        return True
    if not sys.platform.startswith("win"):
        _aware = True
        return False
    ok = False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        try:
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                ok = True
        except Exception:
            ok = False
        if not ok:
            try:
                ok = ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0
            except Exception:
                ok = False
        if not ok:
            try:
                ok = bool(user32.SetProcessDPIAware())
            except Exception:
                ok = False
    except Exception:
        ok = False
    _aware = True
    return ok


def scale_factor(window=None, default: float = 1.0) -> float:
    """Real DPI/96, clamped. 1.5 on a 150% display, 1.0 in a safe fallback."""
    if not sys.platform.startswith("win"):
        return default
    dpi = 0
    try:
        import ctypes
        user32 = ctypes.windll.user32
        if window is not None:
            try:
                dpi = int(user32.GetDpiForWindow(int(window.winfo_id())))
            except Exception:
                dpi = 0
        if not dpi:
            try:
                dpi = int(user32.GetDpiForSystem())
            except Exception:
                dpi = 0
        if not dpi:
            try:
                hdc = user32.GetDC(0)
                dpi = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))
                user32.ReleaseDC(0, hdc)
            except Exception:
                dpi = 0
    except Exception:
        dpi = 0
    if dpi <= 0:
        return default
    return max(1.0, min(MAX_SCALE, dpi / 96.0))


# ── shapes ────────────────────────────────────────────────────────────────────

def _band(draw, W: int, H: int, radii, ox: int = 0) -> None:
    """Fill a rectangle with one radius per corner, inside an inset of ox.

    Three horizontal bands do the body — the top and bottom ones are the ones
    pulled in by the corner radii — and a quarter-disc sits in each corner.
    Filling the whole rectangle first and cutting corners afterwards is the same
    shape but blurs the corners; this keeps them exact.
    """
    tl, tr, br, bl = radii
    x0, y0, x1, y1 = ox, ox, W - 1 - ox, H - 1 - ox
    if x1 <= x0 or y1 <= y0:
        return
    if tl or tr:
        draw.rectangle([x0 + tl, y0, x1 - tr, y0 + tl], fill=255)
    draw.rectangle([x0, y0 + tl, x1, y1 - bl], fill=255)
    if bl or br:
        draw.rectangle([x0 + bl, y1 - bl, x1 - br, y1], fill=255)
    if tl:
        draw.pieslice([x0, y0, x0 + 2 * tl, y0 + 2 * tl], 180, 270, fill=255)
    if tr:
        draw.pieslice([x1 - 2 * tr, y0, x1, y0 + 2 * tr], 270, 360, fill=255)
    if br:
        draw.pieslice([x1 - 2 * br, y1 - 2 * br, x1, y1], 0, 90, fill=255)
    if bl:
        draw.pieslice([x0, y1 - 2 * bl, x0 + 2 * bl, y1], 90, 180, fill=255)


def _mask(w: int, h: int, radii, ss: int):
    """An antialiasing mask at ss times the target size, one radius per corner."""
    from PIL import Image, ImageDraw

    W, H = max(1, w * ss), max(1, h * ss)
    mask = Image.new("L", (W, H), 0)
    draw = ImageDraw.Draw(mask)
    tl, tr, br, bl = [max(0, min(int(round(r * ss)), W // 2, H // 2)) for r in radii]
    _band(draw, W, H, (tl, tr, br, bl))
    return mask, (tl, tr, br, bl), ss


def shape_image(w: int, h: int, radii, fill: str, outline: str | None = None,
                outline_w: int = 1, key: str | None = KEY):
    """RGB image of the shape, antialiased, flattened onto the transparent key.

    Returns None when Pillow is absent so callers can fall back.
    """
    w, h = max(1, int(w)), max(1, int(h))
    radii = tuple(float(r) for r in radii)
    cache_key = (w, h, radii, fill, outline, int(outline_w), key)
    hit = _shapes.get(cache_key)
    if hit is not None:
        return hit
    if not available():
        return None

    from PIL import Image, ImageChops

    mask, scaled, ss = _mask(w, h, radii, SUPERSAMPLE)
    small = mask.resize((w, h), Image.LANCZOS)
    base = Image.new("RGB", (w, h), key or fill)

    if outline:
        inner = Image.new("L", mask.size, 0)
        from PIL import ImageDraw
        d = ImageDraw.Draw(inner)
        W, H = mask.size
        ox = max(1, int(outline_w) * ss)
        tl, tr, br, bl = [max(0, r - ox) for r in scaled]
        _band(d, W, H, (tl, tr, br, bl), ox)
        ring = ImageChops.subtract(mask, inner).resize((w, h), Image.LANCZOS)
        base.paste(Image.new("RGB", (w, h), outline), (0, 0), ring)

    base.paste(Image.new("RGB", (w, h), fill), (0, 0), small)
    _shapes[cache_key] = base
    return base


def bitmap(canvas, w: int, h: int, radii, fill: str, outline: str | None = None,
           outline_w: int = 1, key: str | None = KEY):
    """A cached Tk PhotoImage of the shape, or None when Pillow is absent."""
    img = shape_image(w, h, radii, fill, outline, outline_w, key)
    if img is None:
        return None
    cache_key = (id(canvas), int(w), int(h), tuple(float(r) for r in radii), fill,
                 outline, int(outline_w), key)
    hit = _photos.get(cache_key)
    if hit is not None:
        return hit
    try:
        from PIL import ImageTk
        photo = ImageTk.PhotoImage(img, master=canvas)
    except Exception:
        return None
    _photos[cache_key] = photo
    return photo


def clear_cache() -> None:
    _shapes.clear()
    _photos.clear()


def corner_alpha(img, w: int, h: int, r: int, key: str = KEY) -> tuple[int, int]:
    """(distance from the key at a corner, distance at the middle) as a test hook.

    The image is flattened onto the key colour, so a pixel equal to the key is
    fully transparent and anything else is visible. 0 means transparent.
    """
    kr, kg, kb = (int(key[1:3], 16), int(key[3:5], 16), int(key[5:7], 16))

    def d2(x, y):
        px = img.getpixel((x, y))
        px = (px, px, px) if isinstance(px, int) else px[:3]
        return abs(px[0] - kr) + abs(px[1] - kg) + abs(px[2] - kb)

    return d2(0, 0), d2(w // 2, h // 2)
