"""Adapter contract.

One narrow method per stage. Every adapter has a noop twin so a project that
lacks a stage is a one-line profile change rather than an engine edit.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field


class Status:
    OK = "ok"
    BLOCKED = "blocked"
    FAILED = "failed"
    SKIPPED = "skipped"
    NEEDS_HUMAN = "needs_human"


@dataclass
class Result:
    status: str
    detail: str = ""
    data: dict = field(default_factory=dict)

    @property
    def ok(self):
        return self.status == Status.OK


def ok(detail="", **data):
    return Result(Status.OK, detail, data)


def skipped(why="stage not used by this project"):
    return Result(Status.SKIPPED, why)


def failed(detail, **data):
    return Result(Status.FAILED, detail, data)


def needs_human(detail):
    return Result(Status.NEEDS_HUMAN, detail)


class Adapter:
    """Base. Subclasses set `stage` and override what they support."""

    stage = "base"
    needs_cursor = False

    def __init__(self, cfg: dict, ctx):
        self.cfg = cfg or {}
        self.ctx = ctx

    def available(self) -> bool:
        return True

    def __repr__(self):
        return f"<{type(self).__name__} stage={self.stage}>"


class Noop(Adapter):
    """Explicitly does nothing, and says so rather than pretending to succeed."""

    def run(self, **kwargs):
        return skipped(f"{self.stage}: noop")


REGISTRY: dict[str, dict[str, type]] = {}


def register(stage: str, kind: str):
    def deco(cls):
        REGISTRY.setdefault(stage, {})[kind] = cls
        cls.stage = stage
        return cls

    return deco


def build(stage: str, cfg: dict, ctx) -> Adapter:
    cfg = cfg or {}
    kind = cfg.get("kind", "noop")
    table = REGISTRY.get(stage, {})
    if kind not in table:
        raise KeyError(f"adapter stage '{stage}' has no kind '{kind}' (have: {sorted(table) or 'none'})")
    return table[kind](cfg, ctx)


def elapsed_since(t0: float) -> int:
    return int(time.time() - t0)
