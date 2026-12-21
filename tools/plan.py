"""Cycle planning.

No model runs inside the exe, so a plan is assembled deterministically: the
triage class picks a remedy out of the profile's playbook, the remedy names the
files it will touch and why, and the engine refuses to patch anything else.

Every plan carries a written hypothesis. Cycle 3 can then read cycle 1's theory
instead of re-thrashing the same file.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets

# Where a project has no playbook entry for a class, these still apply: they are
# cheap, safe, and every deploy pipeline wants a fresh stamp.
BUILD_STAMP = ".deploy-stamp"


class PlanError(Exception):
    pass


class Op:
    def __init__(self, kind, file, **kw):
        self.kind = kind
        self.file = file
        self.args = kw

    def as_dict(self):
        return {"op": self.kind, "file": self.file, **self.args}


def _digest(text: str, n: int = 8) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:n]


def remedy_for(profile: dict, cls: str) -> dict:
    playbook = profile.get("remedies") or {}
    entry = playbook.get(cls) or playbook.get("*")
    if not entry:
        raise PlanError(
            f"no remedy for class '{cls}' and no '*' fallback in the profile playbook"
        )
    return entry


def build(profile: dict, cycle: int, cls: str | None, previous: list[dict]) -> dict:
    """Assemble one cycle's plan: hypothesis, cited files, concrete ops."""
    remedy = remedy_for(profile, cls or "stamp")
    tried = {h.get("remedy") for h in previous}

    hypothesis = remedy.get("hypothesis") or f"{cls}: applying {remedy.get('name', 'remedy')}"
    if remedy.get("name") in tried:
        hypothesis += " (retry -- this remedy already ran once)"

    ops: list[Op] = []
    for spec in remedy.get("ops", []):
        args = {k: v for k, v in spec.items() if k not in ("op", "file")}
        for key, val in list(args.items()):
            if isinstance(val, str) and "{{" in val:
                args[key] = (
                    val.replace("{{token}}", secrets.token_hex(4))
                    .replace("{{cycle}}", str(cycle))
                    .replace("{{class}}", cls or "stamp")
                )
        ops.append(Op(spec["op"], spec["file"], **args))

    # A fresh stamp every cycle, so no two cycles can be served the same bytes.
    if remedy.get("stamp", True):
        ops.append(
            Op(
                "write",
                BUILD_STAMP,
                content=f"{cycle} {cls or 'stamp'} {secrets.token_hex(8)}\n",
                reason="cache-bust so the edge cannot hand back the previous cycle's bytes",
            )
        )

    cited = []
    for op in ops:
        if op.file not in cited:
            cited.append(op.file)

    return {
        "cycle": cycle,
        "class": cls or "stamp",
        "remedy": remedy.get("name", "stamp"),
        "hypothesis": hypothesis,
        "declared": cited,
        "ops": [op.as_dict() for op in ops],
        "confidence": remedy.get("confidence", "medium"),
        "digest": _digest(json.dumps([o.as_dict() for o in ops], sort_keys=True) + hypothesis),
    }


# ---------------------------------------------------------------- applying ops


def _read(path):
    try:
        with open(path, "r", encoding="utf-8", errors="surrogateescape") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def _write(path, text):
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(text)


def _apply_op(root, op, report):
    from pathlib import Path

    target = Path(root) / op["file"]
    kind = op["op"]

    if kind == "write":
        target.parent.mkdir(parents=True, exist_ok=True)
        _write(target, op.get("content", ""))
        report.append(f"wrote {op['file']}")
        return

    original = _read(target)
    if original is None:
        if op.get("optional"):
            report.append(f"skipped {op['file']} (absent, optional)")
            return
        raise PlanError(f"op targets a missing file: {op['file']}")

    if kind == "append":
        text = op.get("content", "")
        if text in original:
            report.append(f"{op['file']} already had the line, left alone")
            return
        _write(target, original.rstrip("\n") + "\n" + text)
        report.append(f"appended to {op['file']}")
        return

    if kind == "replace":
        find = op.get("find", "")
        repl = op.get("replace", "")
        if find not in original:
            if op.get("optional"):
                report.append(f"skipped {op['file']} (pattern absent, optional)")
                return
            raise PlanError(f"pattern not found in {op['file']}: {find!r}")
        count = op.get("count", 1)
        _write(target, original.replace(find, repl, count))
        report.append(f"replaced in {op['file']}")
        return

    if kind == "regex":
        pattern = re.compile(op["pattern"], re.MULTILINE)
        new, n = pattern.subn(op.get("replace", ""), original, count=op.get("count", 1))
        if n == 0:
            if op.get("optional"):
                report.append(f"skipped {op['file']} (regex no match, optional)")
                return
            raise PlanError(f"regex no match in {op['file']}: {op['pattern']!r}")
        _write(target, new)
        report.append(f"rewrote {op['file']} ({n} match{'es' if n > 1 else ''})")
        return

    if kind == "rotate":
        """Regenerate a path token in place -- the workhorse for signature dodging."""
        pattern = re.compile(op["pattern"], re.MULTILINE)
        alphabet = op.get("alphabet", "abcdefghijklmnopqrstuvwxyz")
        length = op.get("length", 7)
        replacements: dict[str, str] = {}

        def sub(match):
            key = match.group(0)
            if key not in replacements:
                replacements[key] = "".join(secrets.choice(alphabet) for _ in range(length))
            return replacements[key]

        new, n = pattern.subn(sub, original)
        if n == 0:
            if op.get("optional"):
                report.append(f"skipped {op['file']} (nothing to rotate, optional)")
                return
            raise PlanError(f"nothing to rotate in {op['file']}")
        _write(target, new)
        report.append(f"rotated {len(replacements)} token(s) in {op['file']}")
        # A rotation usually has to be mirrored into the files that reference it.
        mirrors = op.get("mirror", [])
        for rel in mirrors:
            side = _read(Path(root) / rel)
            if side is None:
                report.append(f"mirror target missing: {rel}")
                continue
            for old, fresh in replacements.items():
                side = side.replace(old, fresh)
            _write(Path(root) / rel, side)
            report.append(f"mirrored rotation into {rel}")
        return

    raise PlanError(f"unknown op kind: {kind}")


def apply(root, plan: dict) -> list[str]:
    report: list[str] = []
    for op in plan["ops"]:
        _apply_op(root, op, report)
    return report
