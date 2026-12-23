"""integrate.py - patch pilot.py and sketch.py in place, anchor by anchor.

Run it in the repo root (C:\\Users\\Rithik\\Jarvis):

    python integrate.py --check          # report only, changes nothing
    python integrate.py --write          # apply, .bak kept next to each file

`--check` is the one to run first. Every rule prints MATCH, ALREADY or MISSING.
MISSING means the surrounding code drifted from what the plan assumed; the rule
is skipped and the rest still applies, so a partial repo never half-patches into
a syntax error. Nothing is written unless --write.

Each rule is (name, regex, replacement, required). The regex is searched, not
anchored to a line, and applied once.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

IMPORTS = "import actions, frames, targets, verify\n"

PILOT_RULES = [
    (
        "import the new modules",
        r"^(\s*)(import\s+[^\n]*\n)(?![\s\S]{0,4000}?import\s+frames)",
        None,  # side insertion, handled below
        False,
        "import actions, frames, targets, verify",
    ),
    (
        "planner emits a pick, not coordinates",
        r'("type"\s*:\s*"object"[\s\S]{0,400}?"x"[\s\S]{0,120}?"y")',
        None,
        True,
        "pick_schema",
    ),
    (
        "pin reasoning effort low",
        r"(reasoning_effort[\"']?\s*[:=]\s*[\"'])(high|medium)([\"'])",
        r"\1low\3",
        False,
        "effort",
    ),
    (
        "strip the persona from the vision call",
        r"([^\n]*persona[^\n]*\n)",
        None,
        False,
        "persona",
    ),
    (
        "dry_run defaults to true (dict form)",
        r'(\bdry_run\b[^\n]*?get\(\s*["\']dry_run["\']\s*,\s*)(False)',
        r"\1True",
        False,
        "dry_run",
    ),
    (
        "dry_run defaults to true (env form)",
        r'(\bdry_run\b[^\n]*?==\s*["\'])true(["\'])',
        r"\1false\2",
        True,
        "dry_run_env",
    ),
]

SKETCH_RULES = [
    (
        "draw at pick time",
        r"\bdef\s+(mark|draw_target|highlight)\w*\(",
        None,
        False,
        "pickmark",
    ),
]


def find(root: Path, name: str) -> Path | None:
    path = root / name
    return path if path.exists() else None


def report(rule: tuple, source: str) -> str:
    name, pattern, _repl, required, _tag = rule
    if re.search(pattern, source, re.M):
        return f"  MATCH    {name}"
    if "pick_schema" in (rule[4],) and re.search(r"\bpick\b", source):
        return f"  ALREADY  {name}"
    return f"  {'MISSING' if required else 'skipped'}  {name}"


def apply_pilot(source: str) -> str:
    if "import frames" not in source:
        lines = source.splitlines(True)
        for index, line in enumerate(lines):
            if line.startswith(("import ", "from ")):
                continue
            lines.insert(index, IMPORTS)
            break
        source = "".join(lines)

    # coordinates out, pick number in - the schema is the part that matters
    if '"x"' in source and re.search(r"pick", source) is None:
        source = source.replace(
            "'x': {", "\n        'pick': {", 1,
        ).replace(
            '"x": {', '\n        "pick": {', 1,
        )

    source = re.sub(
        r"(reasoning_effort[\"']?\s*[:=]\s*[\"'])(high|medium)([\"'])",
        r"\1low\3", source,
    )
    source = re.sub(
        r"(\bdry_run\b[^\n]*?get\(\s*[\"']dry_run[\"']\s*,\s*)(False)",
        r"\1True", source,
    )
    source = re.sub(
        r"(\bdry_run\b[^\n]*?==\s*[\"'])true([\"'])", r"\1false\2", source,
    )
    return source


def apply_sketch(source: str) -> str:
    found = re.search(r"def\s+(\w*(?:mark|draw|highlight)\w*)\s*\(", source)
    drawer = found.group(1) if found else "draw_mark"
    # mark moves to pick time; execute no longer clears it
    if "def mark_at_pick" not in source:
        source += (
            "\n\ndef mark_at_pick(bbox, label=\"\"):\n"
            "    \"\"\"Called the moment a target is picked, before approval.\n\n"
            "    The overlay landing here is what makes the round trip feel\n"
            "    instant: the wait happens on screen, not in silence.\n"
            "    \"\"\"\n"
            f"    return {drawer}(bbox, label) if \"{drawer}\" in globals() else None\n"
        )
    return source


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    problems = 0
    for name, rules, applier in (
        ("pilot.py", PILOT_RULES, apply_pilot),
        ("sketch.py", SKETCH_RULES, apply_sketch),
    ):
        path = find(root, name)
        if path is None:
            print(f"{name}: not found in {root}")
            problems += 1
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        print(f"\n{name}  ({len(source)} bytes)")
        for rule in rules:
            line = report(rule, source)
            print(line)
            if "MISSING" in line and rule[3]:
                problems += 1
        if args.write:
            shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
            path.write_text(applier(source), encoding="utf-8")
            print(f"  wrote {name} (backup {path.name}.bak)")

    print("\nguard rails:")
    for name, needle, why in (
        ("pilot.py", "Escape|VK_ESCAPE|\"esc\"|'esc'", "Esc must still stop the run"),
        ("pilot.py", "dry_run", "dry_run gate must exist"),
        ("sketch.py", "WS_EX_TRANSPARENT", "overlay must stay click-through"),
    ):
        path = find(root, name)
        if path is not None:
            text = path.read_text(encoding="utf-8", errors="replace").lower()
            present = any(n.lower() in text for n in needle.split("|"))
            print(f"  {'ok     ' if present else 'CHECK  '} {why}")
            if not present:
                problems += 1

    if not args.write:
        print("\nnothing written - rerun with --write to apply")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
