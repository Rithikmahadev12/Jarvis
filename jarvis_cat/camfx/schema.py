"""The effect spec: what an effect is allowed to say, and whether it is well formed.

A spec is declarative. It names layers, each with a time window in seconds and
fields that may be scalars or two-element tracks ([from, to], eased over the
window). Loading never raises on a bad layer: it records a readable problem and
drops that layer, so one broken effect cannot take the camera down.

Validation is strict about the things that break rendering (unknown layer type,
missing asset, window outside the duration) and forgiving about style.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

LAYERS = {
    "image":   {"required": ("asset",), "optional": ("anchor", "scale", "x", "y", "alpha", "mask", "blend", "rotate", "fade")},
    "particles": {"required": (), "optional": ("emitter", "origin", "count", "life", "speed", "gravity", "size", "colors", "spread", "drift", "additive")},
    "shader":  {"required": ("name",), "optional": ("strength", "region")},
    "mask":    {"required": ("mode",), "optional": ("amount", "from_edge", "ease")},
    "text":    {"required": ("text",), "optional": ("x", "y", "size", "color", "alpha", "font")},
    "flash":   {"required": (), "optional": ("color", "strength")},
    "sound":   {"required": ("asset",), "optional": ("gain")},
}

EMITTERS = {"dust", "ember", "spark", "bubble", "confetti", "snow", "leaf", "smoke"}
ORIGINS = {"feet", "center", "head", "hand", "top", "random", "full"}
MASKS = {"none", "person", "hand", "full", "oval"}
BLENDS = {"over", "add", "screen", "multiply"}
SHADERS = {"glitch", "vhs", "thermal", "invert", "ripple", "rgb_split", "vignette", "bleach", "pixelate"}
MASK_MODES = {"remove", "reveal", "shrink", "outline", "glow"}
ANCHORS = {"feet", "center", "head", "torso", "full", "hand"}

MAX_LAYERS = 32
MAX_DURATION = 30.0


class SpecError(ValueError):
    """A spec that cannot be used at all."""


@dataclass
class Layer:
    type: str
    start: float
    end: float
    fields: dict = field(default_factory=dict)
    name: str = ""

    @property
    def span(self) -> float:
        return max(1e-3, self.end - self.start)

    def at(self, t: float, key: str, default: Any = 0.0) -> Any:
        """Value of key at local time t: scalar, or the track interpolated over the window."""
        raw = self.fields.get(key, default)
        if isinstance(raw, (list, tuple)) and len(raw) == 2 and all(isinstance(v, (int, float)) for v in raw):
            p = min(1.0, max(0.0, (t - self.start) / self.span))
            p = _ease(p, self.fields.get("ease", "smooth"))
            return float(raw[0]) + (float(raw[1]) - float(raw[0])) * p
        return raw

    def alpha_at(self, t: float, default: float = 1.0) -> float:
        return max(0.0, min(1.0, float(self.at(t, "alpha", default) or 0.0)))


@dataclass
class EffectSpec:
    name: str
    title: str
    duration: float
    layers: list
    folder: Optional[Path] = None
    triggers: dict = field(default_factory=dict)
    end_state: str = "restore"
    hold: float = 1.0
    problems: list = field(default_factory=list)
    description: str = ""

    def layer_alpha_sum(self, t: float) -> float:
        return sum(l.alpha_at(t) for l in self.layers if l.type in ("image", "flash"))


def _ease(p: float, kind: str) -> float:
    if kind == "linear":
        return p
    if kind == "out":
        return 1 - (1 - p) ** 3
    if kind == "in":
        return p ** 3
    return p * p * (3 - 2 * p)                      # smooth


def _num(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _window(raw: dict, duration: float) -> tuple:
    """Layers accept at: [start, end] or at: start with dur: length."""
    at = raw.get("at", raw.get("from", 0.0))
    if isinstance(at, (list, tuple)):
        start = _num(at[0] if at else 0.0, 0.0)
        end = _num(at[1] if len(at) > 1 else duration, duration)
    else:
        start = _num(at, 0.0)
        end = start + _num(raw.get("dur", raw.get("to", duration - start)), duration - start)
    start = max(0.0, min(start, duration))
    end = max(start + 0.01, min(end, duration))
    return start, end


def parse(raw: dict, folder: Optional[Path] = None) -> EffectSpec:
    """Build a spec from a mapping. Raises SpecError only for the whole-effect problems."""
    if not isinstance(raw, dict):
        raise SpecError("the spec is not an object")
    name = str(raw.get("name") or (folder.name if folder else "")).strip()
    if not name:
        raise SpecError("the effect needs a name")
    duration = _num(raw.get("duration"), 0.0)
    if duration <= 0:
        raise SpecError(f"{name}: duration must be greater than 0")
    duration = min(duration, MAX_DURATION)
    raw_layers = raw.get("layers") or []
    if not isinstance(raw_layers, list) or not raw_layers:
        raise SpecError(f"{name}: no layers")
    if len(raw_layers) > MAX_LAYERS:
        raise SpecError(f"{name}: more than {MAX_LAYERS} layers")

    spec = EffectSpec(name=name, title=str(raw.get("title") or name.replace("_", " ")),
                      duration=duration, layers=[], folder=folder,
                      triggers=raw.get("triggers") or {}, end_state=str(raw.get("end_state") or "restore"),
                      hold=max(0.0, _num(raw.get("hold"), 1.0)), description=str(raw.get("description") or ""))

    for i, item in enumerate(raw_layers):
        if not isinstance(item, dict):
            spec.problems.append(f"layer {i + 1}: not an object, skipped")
            continue
        kind = str(item.get("type") or "").lower()
        shape = LAYERS.get(kind)
        if not shape:
            spec.problems.append(f"layer {i + 1}: unknown type {kind!r}, skipped")
            continue
        missing = [k for k in shape["required"] if k not in item]
        if missing:
            spec.problems.append(f"layer {i + 1} ({kind}): missing {', '.join(missing)}, skipped")
            continue
        fields = dict(item)
        for key in ("type", "at", "from", "to", "dur", "name"):
            fields.pop(key, None)
        if kind in ("image", "sound"):
            asset = folder / str(item["asset"]) if folder else None
            if asset is None:
                spec.problems.append(f"layer {i + 1} ({kind}): {item['asset']} needs a spec folder, skipped")
                continue
            if not asset.exists():
                spec.problems.append(f"layer {i + 1} ({kind}): asset {item['asset']} not found, skipped")
                continue
        if kind == "particles" and str(item.get("emitter", "dust")) not in EMITTERS:
            fields["emitter"] = "dust"
        start, end = _window(item, duration)
        spec.layers.append(Layer(kind, start, end, fields, str(item.get("name") or "")))

    if not spec.layers:
        raise SpecError(f"{name}: no usable layers")
    spec.layers.sort(key=lambda l: l.start)
    return spec


def load(folder: Path) -> EffectSpec:
    """Read effect.yaml from a folder. JSON is a YAML subset, so the standard library parses it.

    PyYAML is accepted for hand-written YAML when it happens to be installed.
    """
    folder = Path(folder)
    path = folder / "effect.yaml"
    if not path.exists():
        path = folder / "effect.json"
    if not path.exists():
        raise SpecError(f"{folder.name}: no effect.yaml")
    text = path.read_text(encoding="utf-8")
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        try:
            import yaml
            raw = yaml.safe_load(text)
        except ImportError as exc:
            raise SpecError(f"{folder.name}: not JSON, and PyYAML is not installed") from exc
        except Exception as exc:
            raise SpecError(f"{folder.name}: {exc}") from exc
    if isinstance(raw, dict) and not raw.get("name"):
        raw["name"] = folder.name
    return parse(raw, folder)


def dump(spec: EffectSpec) -> str:
    raw = {
        "name": spec.name, "title": spec.title, "duration": round(spec.duration, 2),
        "description": spec.description, "triggers": spec.triggers,
        "end_state": spec.end_state, "hold": spec.hold,
        "layers": [dict({"type": l.type, "at": [round(l.start, 2), round(l.end, 2)]}, **l.fields) for l in spec.layers],
    }
    return json.dumps(raw, indent=2, ensure_ascii=False) + "\n"


def validate_text(text: str, folder: Optional[Path] = None) -> EffectSpec:
    """For generated specs: parse JSON, keeping every readable problem for the preview card."""
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SpecError(f"not valid JSON: {exc}") from exc
    return parse(raw, folder)
