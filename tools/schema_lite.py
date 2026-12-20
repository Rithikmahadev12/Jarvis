"""Small, dependency-free JSON Schema subset.

Supports just enough to fail a bad profile at load, with the offending path and
rule named: type, required, additionalProperties(false), properties, items,
enum, pattern, minimum, maximum, minItems, maxItems and local $ref into `defs`.

Anything the subset does not understand is ignored rather than guessed at.
"""

from __future__ import annotations

import json
import re

MAX_ERRORS = 40


class SchemaError(Exception):
    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors[:6]))


def _type_ok(value, want):
    if want == "object":
        return isinstance(value, dict)
    if want == "array":
        return isinstance(value, list)
    if want == "string":
        return isinstance(value, str)
    if want == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if want == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if want == "boolean":
        return isinstance(value, bool)
    if want == "null":
        return value is None
    return True


def _resolve(root, node):
    seen = 0
    while isinstance(node, dict) and "$ref" in node and seen < 8:
        ref = node["$ref"]
        if not ref.startswith("#/"):
            return node
        target = root
        for part in ref[2:].split("/"):
            target = target.get(part, {}) if isinstance(target, dict) else {}
        node = target
        seen += 1
    return node


def validate(instance, schema, _root=None, _path="$", _errors=None):
    """Return a list of error strings. Empty list means valid."""
    if _root is None:
        _root = schema
    if _errors is None:
        _errors = []

    if len(_errors) >= MAX_ERRORS:
        return _errors

    node = _resolve(_root, schema)
    if not isinstance(node, dict):
        return _errors

    def err(rule, extra=""):
        _errors.append(f"{_path}: {rule}{(' ' + extra) if extra else ''}")

    want = node.get("type")
    if want and not _type_ok(instance, want):
        err("wrong type", f"(wanted {want}, got {type(instance).__name__})")
        return _errors

    if "enum" in node and instance not in node["enum"]:
        err("not one of", str(node["enum"]))

    if isinstance(instance, str):
        pat = node.get("pattern")
        if pat and not re.search(pat, instance):
            err("does not match pattern", repr(pat))
        if "maxLength" in node and len(instance) > node["maxLength"]:
            err("too long", f"(max {node['maxLength']})")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in node and instance < node["minimum"]:
            err("below minimum", str(node["minimum"]))
        if "maximum" in node and instance > node["maximum"]:
            err("above maximum", str(node["maximum"]))

    if isinstance(instance, dict):
        props = node.get("properties", {}) if isinstance(node.get("properties"), dict) else {}
        for key in node.get("required", []):
            if key not in instance:
                _errors.append(f"{_path}: missing required field '{key}'")
        if node.get("additionalProperties") is False:
            for key in instance:
                if key not in props:
                    _errors.append(f"{_path}: unknown field '{key}'")
        for key, sub in props.items():
            if key in instance:
                validate(instance[key], sub, _root, f"{_path}.{key}", _errors)

    if isinstance(instance, list):
        if "minItems" in node and len(instance) < node["minItems"]:
            err("too few items", f"(min {node['minItems']})")
        if "maxItems" in node and len(instance) > node["maxItems"]:
            err("too many items", f"(max {node['maxItems']})")
        item_schema = node.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(instance):
                validate(item, item_schema, _root, f"{_path}[{idx}]", _errors)
                if len(_errors) >= MAX_ERRORS:
                    break

    return _errors


def load_profile(path, schema_path):
    """Validate `path` against `schema_path`; raise SchemaError with named fields."""
    with open(path, "r", encoding="utf-8") as fh:
        try:
            profile = json.load(fh)
        except json.JSONDecodeError as exc:
            raise SchemaError([f"{path}: not valid JSON (line {exc.lineno}: {exc.msg})"])
    with open(schema_path, "r", encoding="utf-8") as fh:
        schema = json.load(fh)

    errors = validate(profile, schema)

    # Cross-field rules the schema subset cannot express. Collected with the
    # schema errors so one load names every broken field, not one at a time.
    extra = []
    if "patch" in profile.get("steps", []) and not profile.get("scope"):
        extra.append("$.scope: a profile with a 'patch' step needs a scope")
    for stage, cfg in (profile.get("adapters") or {}).items():
        if not isinstance(cfg, dict) or "kind" not in cfg:
            extra.append(f"$.adapters.{stage}: missing 'kind'")
    if profile.get("dry_first_cycle") and "push" not in profile.get("steps", []):
        extra.append("$.dry_first_cycle: set but there is no 'push' step")
    if "deploy" in profile.get("steps", []) and (profile.get("adapters", {}).get("deploy", {}) or {}).get("kind") in (None, "noop"):
        extra.append("$.adapters.deploy: 'deploy' is a step but the adapter is a noop")
    if extra or errors:
        raise SchemaError(extra + errors)
    return profile
