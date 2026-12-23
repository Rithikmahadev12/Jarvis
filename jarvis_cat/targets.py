"""targets.py - turn the current screen into a short numbered list of controls.

The point of this module is that the model never emits coordinates. It gets a
list like:

    7  button  "Save"
    8  link    "Downloads"

and answers "7". No pixel arithmetic, no coordinate drift, a handful of tokens
per step. That is most of why Open Skydive feels fast with a small model.

Two sources feed the inventory:

  * the Windows accessibility tree (UIA) - accurate roles and names, but on
    Chromium it is mostly hollow unless renderer accessibility is forced on,
    which `force_renderer_accessibility()` does by prodding the window with
    WM_GETOBJECT
  * Tesseract over the frame - words with boxes, which is what carries browser
    tabs when the tree comes back empty

They are merged, deduped (a UIA element wins over the OCR word sitting on top
of it), capped at 48, and numbered in reading order. Ids are stable across
frames for the same control so drift can be measured later.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Iterable, Optional

MAX_TARGETS = 48
MIN_CONF = 60.0
MIN_SIDE = 6
MAX_SIDE = 4000
MAX_UIA_DEPTH = 14
MAX_UIA_NODES = 2500
OVERLAP_DROP = 0.55          # IoU above which an OCR word is called a duplicate
CHROMIUM_HINTS = ("chrome", "msedge", "brave", "vivaldi", "opera", "chromium")
TESSERACT = os.environ.get("JARVIS_TESSERACT") or "tesseract"

ROLE_HINTS = {
    "button": ("button", "btn", "submit", "toggle"),
    "link": ("link", "a", "href"),
    "field": ("edit", "textfield", "textbox", "search", "combo", "input"),
    "check": ("checkbox", "radio", "check", "switch"),
    "menu": ("menuitem", "menu", "dropdown"),
    "tab": ("tab", "tabitem"),
    "cell": ("cell", "gridcell", "rowitem"),
    "text": ("text", "label", "static"),
}

_NUMBERED = re.compile(r"^\s*(?:pick\s+)?#?(\d{1,3})\s*$", re.I)


@dataclasses.dataclass(slots=True)
class Target:
    id: str
    role: str
    name: str
    bbox: tuple            # left, top, right, bottom
    source: str            # "uia" | "ocr"
    conf: float = 0.0
    number: int = 0

    @property
    def centre(self) -> tuple:
        left, top, right, bottom = self.bbox
        return ((left + right) // 2, (top + bottom) // 2)

    @property
    def area(self) -> int:
        left, top, right, bottom = self.bbox
        return max(0, right - left) * max(0, bottom - top)

    def line(self) -> str:
        label = self.name.replace("\n", " ").strip()[:60]
        return f"{self.number:>2}  {self.role:<6} {label!r}"


@dataclasses.dataclass(slots=True)
class Inventory:
    targets: list
    frame_ts: float = 0.0
    note: str = ""

    def __post_init__(self) -> None:
        for index, target in enumerate(self.targets, 1):
            target.number = index

    def __len__(self) -> int:
        return len(self.targets)

    def __iter__(self):
        return iter(self.targets)

    def by_number(self, number: int) -> Optional[Target]:
        for target in self.targets:
            if target.number == number:
                return target
        return None

    def by_id(self, target_id: str) -> Optional[Target]:
        for target in self.targets:
            if target.id == target_id:
                return target
        return None

    def resolve(self, answer) -> Optional[Target]:
        """Accept 7, '#7', '7' or a stable id."""
        if isinstance(answer, int):
            return self.by_number(answer)
        if not isinstance(answer, str):
            return None
        text = answer.strip()
        match = _NUMBERED.match(text)
        if match:
            return self.by_number(int(match.group(1)))
        return self.by_id(text)

    def prompt_block(self, limit: int = MAX_TARGETS) -> str:
        rows = [t.line() for t in self.targets[:limit]]
        body = "\n".join(rows) if rows else "  (no controls found)"
        head = "id  role   label"
        return f"{head}\n{body}"

    def summary(self) -> dict:
        counts: dict = {}
        for target in self.targets:
            counts[target.source] = counts.get(target.source, 0) + 1
        return {"n": len(self.targets), "sources": counts, "note": self.note}


# --------------------------------------------------------------------------
# ids, merging, filtering
# --------------------------------------------------------------------------


def _stable_id(role: str, name: str, bbox: tuple) -> str:
    left, top, right, bottom = bbox
    cx, cy = (left + right) // 2, (top + bottom) // 2
    raw = f"{role}|{name.strip().lower()[:48]}|{cx // 8},{cy // 8}"
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:12]


def _iou(a: tuple, b: tuple) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    if not inter:
        return 0.0
    area_a = max(1, (ax2 - ax1) * (ay2 - ay1))
    area_b = max(1, (bx2 - bx1) * (by2 - by1))
    return inter / min(area_a, area_b)


def _clean_name(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text[:120]


def _guess_role(word: str, context: str) -> str:
    blob = f"{word} {context}".lower()
    for role, hints in ROLE_HINTS.items():
        if any(h == word.lower() for h in hints):
            return role
    for role, hints in ROLE_HINTS.items():
        if any(h in blob for h in hints):
            return role
    return "text"


def _sane(bbox: tuple) -> bool:
    left, top, right, bottom = bbox
    width, height = right - left, bottom - top
    return width >= MIN_SIDE and height >= MIN_SIDE and width <= MAX_SIDE and height <= MAX_SIDE


def build_from_blocks(blocks: Iterable[dict], limit: int = MAX_TARGETS) -> list:
    """Merge raw blocks (uia or ocr) into a deduped, ordered list of Targets.

    A block is {"role", "name", "bbox", "source", "conf"}. Pure function - no
    screen and no tesseract needed, which is what the bench drives.
    """
    uia: list = []
    ocr: list = []

    for block in blocks:
        name = _clean_name(block.get("name", ""))
        bbox = tuple(int(v) for v in block.get("bbox", (0, 0, 0, 0)))
        if not name or not _sane(bbox):
            continue
        source = block.get("source", "ocr")
        role = (block.get("role") or "").lower()
        if source == "uia":
            role = _guess_role(role, name) if role else _guess_role("", name)
            uia.append(
                Target(
                    id=_stable_id(role, name, bbox),
                    role=role,
                    name=name,
                    bbox=bbox,
                    source="uia",
                    conf=100.0,
                )
            )
        else:
            conf = float(block.get("conf", 0.0) or 0.0)
            if conf < MIN_CONF:
                continue
            ocr.append(
                Target(
                    id=_stable_id("text", name, bbox),
                    role=_guess_role("", name),
                    name=name,
                    bbox=bbox,
                    source="ocr",
                    conf=conf,
                )
            )

    merged: list = []
    for target in uia:
        if any(_iou(target.bbox, other.bbox) > 0.85 for other in merged):
            continue
        merged.append(target)

    for target in sorted(ocr, key=lambda t: -t.conf):
        if any(_iou(target.bbox, other.bbox) > OVERLAP_DROP for other in merged):
            continue
        merged.append(target)

    merged.sort(key=lambda t: (t.bbox[1] // 12, t.bbox[0]))
    return merged[: max(1, min(MAX_TARGETS, limit))]


def build(blocks: Iterable[dict], limit: int = MAX_TARGETS) -> Inventory:
    return Inventory(build_from_blocks(blocks, limit))


# --------------------------------------------------------------------------
# forcing Chromium to expose its tree
# --------------------------------------------------------------------------


def force_renderer_accessibility() -> int:
    """Nudge Chromium/Electron windows into exposing an accessibility tree.

    Chromium leaves its renderer tree switched off until it sees a
    WM_GETOBJECT. Poking every visible browser window is enough to turn it on
    for that window, and it is per-window, so it is done every capture start.
    Returns the number of windows poked (always 0 off Windows).
    """
    if not sys.platform.startswith("win"):
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        WM_GETOBJECT = 0x003D
        OBJID_CLIENT = 0xFFFFFFFC
        SMTO_ABORTIFHUNG = 0x0002
        poked = [0]
        EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd, _lparam):
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0 or not user32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
            klass = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, klass, 256)
            blob = f"{title} {klass.value.lower()}"
            if any(hint in blob for hint in CHROMIUM_HINTS):
                result = wintypes.DWORD()
                user32.SendMessageTimeoutW(
                    hwnd, WM_GETOBJECT, wintypes.WPARAM(0),
                    wintypes.LPARAM(OBJID_CLIENT), SMTO_ABORTIFHUNG, 120,
                    ctypes.byref(result),
                )
                poked[0] += 1
            return True

        user32.EnumWindows(EnumProc(visit), 0)
        return poked[0]
    except Exception:
        return 0


# --------------------------------------------------------------------------
# sources
# --------------------------------------------------------------------------


def uia_blocks(limit: int = MAX_UIA_NODES) -> list:
    """Walk the accessibility tree. Empty if uiautomation is not installed."""
    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return []

    out: list = []
    try:
        root = auto.GetRootControl()

        def walk(node, depth: int):
            if depth > MAX_UIA_DEPTH or len(out) >= limit:
                return
            try:
                children = node.GetChildren()
            except Exception:
                return
            for child in children:
                if len(out) >= limit:
                    return
                try:
                    if not child.IsOffscreen:
                        rect = child.BoundingRectangle
                        name = (child.Name or "").strip()
                        role = (child.ControlTypeName or "").replace("Control", "").lower()
                        if name and rect.width() > MIN_SIDE and rect.height() > MIN_SIDE:
                            out.append(
                                {
                                    "role": role,
                                    "name": name,
                                    "bbox": (rect.left, rect.top, rect.right, rect.bottom),
                                    "source": "uia",
                                }
                            )
                except Exception:
                    pass
                walk(child, depth + 1)

        walk(root, 0)
    except Exception:
        return out
    return out


def ocr_blocks(frame, lang: str = "eng", timeout: float = 6.0) -> list:
    """Run tesseract over the frame and return word blocks above MIN_CONF."""
    exe = TESSERACT if os.path.isabs(TESSERACT) else shutil.which(TESSERACT)
    if not exe:
        return []
    tmpdir = tempfile.mkdtemp(prefix="jvocr-")
    png = os.path.join(tmpdir, "f.png")
    try:
        frame.image.save(png)
        proc = subprocess.run(
            [exe, png, "-", "--psm", "11", "-l", lang, "tsv"],
            capture_output=True, timeout=timeout,
        )
        if proc.returncode != 0:
            return []
        text = proc.stdout.decode("utf-8", "replace")
    except Exception:
        return []
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    lines = text.splitlines()
    if not lines:
        return []
    header = lines[0].split("\t")
    try:
        col = {name: idx for idx, name in enumerate(header)}
    except Exception:
        return []

    out: list = []
    for row in lines[1:]:
        parts = row.split("\t")
        if len(parts) < len(header):
            continue
        try:
            word = parts[col.get("text", 11)]
            conf = float(parts[col.get("conf", 10)] or 0)
            left = int(parts[col["left"]])
            top = int(parts[col["top"]])
            width = int(parts[col["width"]])
            height = int(parts[col["height"]])
        except Exception:
            continue
        if not word.strip() or conf < MIN_CONF:
            continue
        out.append(
            {
                "role": "text",
                "name": word,
                "bbox": (left, top, left + width, top + height),
                "source": "ocr",
                "conf": conf,
            }
        )
    return out


def gather(frame, use_uia: bool = True, limit: int = MAX_TARGETS) -> Inventory:
    """Full inventory for one frame. UIA first, OCR always as the floor."""
    blocks: list = []
    note = ""
    if use_uia:
        blocks.extend(uia_blocks())
    if not blocks:
        note = "uia empty - ocr only"
    blocks.extend(ocr_blocks(frame))
    inventory = build(blocks, limit)
    inventory.frame_ts = frame.ts_end
    inventory.note = note
    return inventory


def drift_px(first: Optional[Target], second: Optional[Target]) -> float:
    if first is None or second is None:
        return float("inf")
    ax, ay = first.centre
    bx, by = second.centre
    return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5


if __name__ == "__main__":
    demo = [
        {"role": "button", "name": "Save", "bbox": (10, 10, 90, 34), "source": "uia"},
        {"role": "text", "name": "Save", "bbox": (12, 12, 88, 32), "source": "ocr", "conf": 91},
        {"role": "text", "name": "Downloads", "bbox": (10, 60, 120, 80), "source": "ocr", "conf": 88},
    ]
    inv = build(demo)
    print(inv.prompt_block())
    print("dedupe kept:", len(inv), "resolved:", inv.resolve("2").name if inv.resolve("2") else None)
    print("uia forced:", force_renderer_accessibility())
