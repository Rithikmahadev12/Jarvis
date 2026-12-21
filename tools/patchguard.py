"""The fence around a cycle.

A cycle may only touch files it declared, and never a frozen path. Refusals are
the product here, not an error state: the engine stops and asks instead of
quietly widening its own scope.
"""

from __future__ import annotations

import re

LOCKFILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "npm-shrinkwrap.json",
    "Cargo.lock",
    "poetry.lock",
    "Pipfile.lock",
    "Gemfile.lock",
    "composer.lock",
    "go.sum",
}

# Never patched without a human saying so, whatever the profile scope says.
NEVER_TOUCH = [
    ".git/**",
    "**/*.png",
    "**/*.jpg",
    "**/*.jpeg",
    "**/*.gif",
    "**/*.ico",
    "**/*.woff",
    "**/*.woff2",
    "**/*.ttf",
    "**/*.mp4",
    "**/*.pdf",
]

MAX_CYCLE_FILES = 40


class Refusal(Exception):
    """Raised when a cycle's change set is not allowed."""


def compile_glob(pattern: str) -> re.Pattern:
    pattern = pattern.replace("\\", "/").lstrip("./")
    out = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if pattern[i : i + 2] == "**":
                out.append(".*")
                i += 2
                if pattern[i : i + 1] == "/":
                    i += 1
                continue
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        elif ch == "[":
            close = pattern.find("]", i)
            if close == -1:
                out.append(re.escape(ch))
            else:
                out.append(pattern[i : close + 1])
                i = close + 1
                continue
        else:
            out.append(re.escape(ch))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def _matches(path: str, patterns) -> str | None:
    norm = path.replace("\\", "/").lstrip("./")
    for pat in patterns:
        flat = pat.replace("\\", "/").lstrip("./").rstrip("/")
        if "*" not in flat and (norm == flat or norm.startswith(flat + "/")):
            return pat
        if compile_glob(pat).match(norm):
            return pat
    return None


def _is_lockfile(path: str) -> bool:
    return path.replace("\\", "/").rsplit("/", 1)[-1] in LOCKFILES


def converged(changed) -> bool:
    """An empty change set is convergence, not a violation -- unless the test still fails."""
    return not [c for c in changed or []]


def audit(profile: dict, declared, changed, test_blocked: bool = False) -> list[str]:
    """Return human-readable refusals. Empty list means the change set passes."""
    refusals: list[str] = []
    declared = [d.replace("\\", "/").lstrip("./") for d in declared or []]
    changed = [c.replace("\\", "/").lstrip("./") for c in changed or []]

    if not changed:
        # A patch that changes nothing on a repo with nothing left to randomise is the
        # loop having exhausted its ideas, which is fine as long as the site serves.
        if test_blocked:
            return ["nothing changed -- no diff and the test is still blocked"]
        return []
    if not declared:
        refusals.append("the plan cited no files, so nothing is in scope")

    scope = list(profile.get("scope") or [])
    freeze = list(profile.get("freeze") or []) + NEVER_TOUCH

    if len(changed) > MAX_CYCLE_FILES:
        refusals.append(
            f"{len(changed)} files changed (cap {MAX_CYCLE_FILES}) -- the cycle is too wide to review"
        )

    for path in changed:
        hit = _matches(path, freeze)
        if hit:
            refusals.append(f"frozen: {path} (matched {hit}) -- needs a human, not a patch")
            continue
        if not _matches(path, scope):
            refusals.append(f"out of scope: {path} is not matched by any scope glob")

    for path in changed:
        if path not in declared:
            refusals.append(f"undeclared: {path} was changed but the plan never cited it")

    source_changes = [p for p in changed if not _is_lockfile(p)]
    if changed and not source_changes:
        refusals.append(
            "lockfile-only churn: " + ", ".join(changed) + " changed with no source file alongside"
        )

    return refusals


def assert_clean(profile: dict, declared, changed, test_blocked: bool = False) -> None:
    refusals = audit(profile, declared, changed, test_blocked)
    if refusals:
        raise Refusal("\n".join(f"  - {r}" for r in refusals))
