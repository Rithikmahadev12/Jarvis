"""Image maths on plain numpy arrays, with cv2 used for the heavy paths when it is installed.

Every function here takes and returns uint8 HxWx3 RGB (or float HxW masks) so the
renderer and the tests agree on one representation. cv2 is optional at import time:
the exe ships opencv-python-headless, but the headless tests run without it.
"""

from __future__ import annotations

import numpy as np

try:                                    # fast paths only; every one has a numpy fallback
    import cv2
    HAVE_CV2 = True
except ImportError:
    cv2 = None
    HAVE_CV2 = False


def resize(img: np.ndarray, size: tuple) -> np.ndarray:
    """size is (w, h). Nearest-neighbour without cv2, area-stepped with it."""
    w, h = int(size[0]), int(size[1])
    if img is None or img.size == 0 or (img.shape[1], img.shape[0]) == (w, h):
        return img
    if HAVE_CV2:
        interp = cv2.INTER_AREA if w * h < img.shape[0] * img.shape[1] else cv2.INTER_LINEAR
        return cv2.resize(img, (w, h), interpolation=interp)
    ys = (np.arange(h) * img.shape[0] / h).astype(np.int32).clip(0, img.shape[0] - 1)
    xs = (np.arange(w) * img.shape[1] / w).astype(np.int32).clip(0, img.shape[1] - 1)
    return img[ys][:, xs]


def resize_mask(mask: np.ndarray, size: tuple) -> np.ndarray:
    """Bilinear mask resize, clamped to 0..1."""
    w, h = int(size[0]), int(size[1])
    if mask is None or mask.size == 0 or (mask.shape[1], mask.shape[0]) == (w, h):
        return mask
    if HAVE_CV2:
        return cv2.resize(mask.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR).clip(0.0, 1.0)
    ys = np.linspace(0, mask.shape[0] - 1, h)
    xs = np.linspace(0, mask.shape[1] - 1, w)
    y0 = np.floor(ys).astype(np.int32)
    y1 = np.minimum(y0 + 1, mask.shape[0] - 1)
    x0 = np.floor(xs).astype(np.int32)
    x1 = np.minimum(x0 + 1, mask.shape[1] - 1)
    fy = (ys - y0)[:, None]
    fx = (xs - x0)[None, :]
    top = mask[y0][:, x0] * (1 - fx) + mask[y0][:, x1] * fx
    bot = mask[y1][:, x0] * (1 - fx) + mask[y1][:, x1] * fx
    return (top * (1 - fy) + bot * fy).clip(0.0, 1.0).astype(np.float32)


def box_blur(img: np.ndarray, radius: int) -> np.ndarray:
    """Cheap separable blur. Enough for feathering and soft focus."""
    r = int(radius)
    if r < 1:
        return img
    out = img.astype(np.float32)
    for _ in range(2):
        pad = np.pad(out, ((r, r), (0, 0)) + ((0, 0),) * (out.ndim - 2), mode="edge")
        acc = np.zeros_like(out)
        for i in range(2 * r + 1):
            acc += pad[i:i + out.shape[0]]
        out = acc / (2 * r + 1)
        pad = np.pad(out, ((0, 0), (r, r)) + ((0, 0),) * (out.ndim - 2), mode="edge")
        acc = np.zeros_like(out)
        for i in range(2 * r + 1):
            acc += pad[:, i:i + out.shape[1]]
        out = acc / (2 * r + 1)
    return out if img.dtype == np.float32 else np.clip(out, 0, 255).astype(img.dtype)


def alpha_over(dst: np.ndarray, src: np.ndarray, alpha: np.ndarray, additive: bool = False) -> np.ndarray:
    """Composite src onto dst in place-ish (returns dst). alpha is HxW float 0..1."""
    if src is None or alpha is None:
        return dst
    a = alpha
    if a.ndim == 2:
        a = a[..., None]
    src_f = src.astype(np.float32)
    dst_f = dst.astype(np.float32)
    if additive:
        out = dst_f + src_f * a
    else:
        out = dst_f * (1.0 - a) + src_f * a
    dst[...] = np.clip(out, 0, 255).astype(np.uint8)
    return dst


def chroma_key(rgb: np.ndarray, key=(255, 0, 255), tol: int = 90, feather: int = 28) -> np.ndarray:
    """Alpha from colour distance to the key, 0 where the pixel is the key colour."""
    f = rgb.astype(np.float32)
    dist = np.sqrt(((f - np.array(key, np.float32)) ** 2).sum(axis=2))
    a = np.clip((dist - tol) / max(1, feather), 0.0, 1.0)
    return a.astype(np.float32)


def stamp_round(frame: np.ndarray, cx: float, cy: float, radius: float,
                color, alpha: float, additive: bool = True) -> None:
    """One soft round dab, clipped to the frame. Used by the particle renderer."""
    h, w = frame.shape[:2]
    r = int(max(1.0, radius))
    x0, x1 = int(cx) - r, int(cx) + r + 1
    y0, y1 = int(cy) - r, int(cy) + r + 1
    if x1 <= 0 or y1 <= 0 or x0 >= w or y0 >= h:
        return
    sx0, sy0 = max(0, x0), max(0, y0)
    sx1, sy1 = min(w, x1), min(h, y1)
    yy = np.arange(sy0, sy1)[:, None] - cy
    xx = np.arange(sx0, sx1)[None, :] - cx
    d = np.sqrt(xx * xx + yy * yy) / max(1.0, radius)
    a = np.clip(1.0 - d, 0.0, 1.0) ** 1.6 * alpha
    if a.max() <= 0.003:
        return
    region = frame[sy0:sy1, sx0:sx1].astype(np.float32)
    col = np.array(color, np.float32)
    if additive:
        region += col[None, None, :] * a[..., None]
    else:
        region = region * (1 - a[..., None]) + col[None, None, :] * a[..., None]
    frame[sy0:sy1, sx0:sx1] = np.clip(region, 0, 255).astype(np.uint8)


def dissolve_threshold(noise: np.ndarray, cut: float) -> np.ndarray:
    """Binary alpha from a noise field and a 0..1 cut, for a grainy dissolve."""
    return (noise > (1.0 - np.clip(cut, 0.0, 1.0))).astype(np.float32)


def noise_field(h: int, w: int, scale: int = 8, seed: int = 7) -> np.ndarray:
    """Blocky value noise 0..1, stable per seed, upscaled to hxw."""
    rng = np.random.default_rng(seed)
    small = rng.random((max(2, h // max(2, scale)), max(2, w // max(2, scale)))).astype(np.float32)
    return resize_mask(small, (w, h))


def to_bgr(frame_rgb: np.ndarray) -> np.ndarray:
    return frame_rgb[..., ::-1].copy() if frame_rgb is not None else frame_rgb
