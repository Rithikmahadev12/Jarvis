"""Making an effect from a sentence: brain -> spec -> art -> folder.

The model is asked for the spec JSON only, against the primitive list, and the
answer is validated by the same schema the hand-written effects use. Art is
requested only for names the spec invents, drawn on magenta and chroma-keyed to a
transparent PNG. If the brain or the image model is unreachable, the effect is
written with its procedural layers only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from . import imgutil, schema

SYSTEM = """You write camera effects for a webcam renderer. Answer with JSON only: no prose, no code fences.

{"name":"snake_case","title":"Short name","duration":seconds,"end_state":"restore"|"stay","hold":seconds,
 "layers":[layer, ...]}

Every layer has "type" and "at":[start,end] in seconds. Layers:
 image: {asset, anchor:feet|center|head|torso|full|hand, mask:none|person|hand|oval|full, scale:[from,to], x:[from,to], y:[from,to], alpha:[from,to], blend:over|add|screen|multiply}
 particles: {emitter:dust|ember|spark|bubble|confetti|snow|leaf|smoke, origin:feet|center|head|hand|top|random|full, speed, spread, additive}
 shader: {name:glitch|vhs|thermal|invert|ripple|rgb_split|vignette|bleach|pixelate, strength:[from,to], region:full|person}
 mask: {mode:remove|reveal|shrink|outline|glow, amount:[from,to]} - remove takes the person out of frame
 text: {text, x, y, size, color:[r,g,b], alpha:[from,to]}
 flash: {color:[r,g,b], strength:[from,to]}
 sound: {asset, gain}

Rules: 2-7 layers, 1-5 seconds unless told otherwise. Anything that makes the
person vanish uses a mask layer first, then dust or embers after it, in that order.
Art you may reuse as-is: art/suit.png, art/helmet.png, art/gauntlet.png.
Only invent an asset when nothing fits, named art/<word>.png.
JSON only."""


def clean_json(text: str) -> str:
    t = re.sub(r"^\s*```[a-z]*\s*", "", (text or "").strip(), flags=re.I)
    t = re.sub(r"\s*```\s*$", "", t)
    start, end = t.find("{"), t.rfind("}")
    return t[start:end + 1] if start >= 0 and end > start else t


def _slug(text: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "_", (text or "effect").lower()).strip("_") or "effect")[:40]


def _fix(raw: dict) -> dict:
    raw = dict(raw or {})
    raw["name"] = _slug(str(raw.get("name") or raw.get("title") or "effect"))
    raw.setdefault("title", raw["name"].replace("_", " ").title())
    try:
        raw["duration"] = max(0.6, min(8.0, float(raw.get("duration") or 3.0)))
    except (TypeError, ValueError):
        raw["duration"] = 3.0
    raw["end_state"] = "stay" if raw.get("end_state") == "stay" else "restore"
    layers = raw.get("layers") or []
    if isinstance(layers, dict):
        layers = list(layers.values())
    for layer in layers:
        if isinstance(layer, dict) and "at" not in layer and "from" not in layer:
            layer["at"] = [0.0, raw["duration"]]
        if isinstance(layer, dict) and isinstance(layer.get("at"), (int, float)):
            layer["at"] = [float(layer["at"]), raw["duration"]]
    raw["layers"] = layers
    return raw


def wanted_art(spec: schema.EffectSpec, folder: Path) -> list:
    out = []
    for layer in spec.layers:
        asset = layer.fields.get("asset")
        if layer.type != "image" or not asset or not str(asset).startswith("art/"):
            continue
        if not (folder / str(asset)).exists() and str(asset) not in out:
            out.append(str(asset))
    return out


def build(folder: Path, raw: dict) -> schema.EffectSpec:
    folder.mkdir(parents=True, exist_ok=True)
    spec = schema.parse(_fix(raw), folder)
    (folder / "effect.yaml").write_text(schema.dump(spec), encoding="utf-8")
    return spec


def ask_brain(description: str, ask) -> dict:
    return json.loads(clean_json(ask(f"{SYSTEM}\n\nMake a camera effect for: {description}\nJSON only.")))


def key_art(src: Path, dst: Path, threshold: int = 92, max_width: int = 900) -> bool:
    """Chroma-key a magenta drawing into a trimmed RGBA png."""
    try:
        from PIL import Image
        img = np.asarray(Image.open(src).convert("RGB")).astype(np.uint8)
        if img.shape[1] > max_width:
            img = imgutil.resize(img, (max_width, int(img.shape[0] * max_width / img.shape[1])))
        alpha = imgutil.chroma_key(img, (255, 0, 255), threshold, 44)
        ys, xs = np.where(alpha > 0.06)
        if len(ys):
            pad = 4
            img = img[max(0, ys.min() - pad):ys.max() + pad, max(0, xs.min() - pad):xs.max() + pad]
            alpha = alpha[max(0, ys.min() - pad):ys.max() + pad, max(0, xs.min() - pad):xs.max() + pad]
        dst.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(np.dstack([img, (alpha * 255).astype(np.uint8)]), "RGBA").save(dst)
        return True
    except Exception:
        return False


def create(description: str, root: Path, ask=None, draw=None, name: str | None = None) -> dict:
    """The whole job: {ok, spec, folder, art, problems, note}. Never raises."""
    result = {"ok": False, "spec": None, "folder": None, "art": [], "problems": [], "note": ""}
    raw = None
    if ask is not None:
        try:
            raw = ask_brain(description, ask)
        except Exception as exc:
            result["problems"].append(f"the brain did not answer usably: {exc}")
    if raw is None:
        raw = _fallback(description)
        result["note"] = "built from the template, no brain"
    if name:
        raw["name"] = name
    folder = root / _slug(str(raw.get("name") or description))
    try:
        spec = build(folder, raw)
    except schema.SpecError as exc:
        result["problems"].append(str(exc))
        return result
    result["problems"].extend(spec.problems)
    result.update(spec=spec, folder=folder)
    if draw:
        for rel in wanted_art(spec, folder):
            try:
                made = draw(f"{Path(rel).stem}, isolated on a flat pure magenta #FF00FF background, "
                            f"centred, no shadow, no text, for a webcam effect: {description}")
                if made and key_art(Path(made), folder / rel):
                    result["art"].append(rel)
                else:
                    result["problems"].append(f"art {rel} could not be used")
            except Exception as exc:
                result["problems"].append(f"art {rel}: {exc}")
    result["ok"] = bool(spec.layers)
    return result


def _fallback(description: str) -> dict:
    words = (description or "").lower()
    gone = any(w in words for w in ("vanish", "disappear", "gone", "dust", "crumble"))
    dark = any(w in words for w in ("horror", "scary", "creepy", "vhs"))
    layers = []
    if dark or "glitch" in words:
        layers.append({"type": "shader", "name": "vhs" if dark else "glitch",
                       "strength": [0.1, 0.85], "at": [0.0, 0.6]})
    if gone:
        layers += [{"type": "flash", "color": [255, 236, 200], "strength": [0.0, 0.75], "at": [0.15, 0.35]},
                   {"type": "mask", "mode": "remove", "amount": [0.0, 1.0], "at": [0.3, 1.2]},
                   {"type": "particles", "emitter": "dust", "origin": "feet", "speed": 220, "at": [0.4, 1.6]},
                   {"type": "particles", "emitter": "ember", "origin": "feet", "speed": 160, "at": [0.55, 1.6]}]
        return {"name": _slug(description), "title": (description or "effect")[:40], "duration": 2.0,
                "end_state": "stay", "layers": layers}
    layers.append({"type": "particles", "emitter": "spark", "origin": "center", "speed": 220, "at": [0.1, 1.2]})
    return {"name": _slug(description), "title": (description or "effect")[:40], "duration": 1.4,
            "end_state": "restore", "layers": layers}
