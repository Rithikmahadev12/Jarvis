"""actions.py - one record per step, so a revision kills the right thing.

Today an interrupt is all-or-nothing: the run stops. Open Skydive splits it into
three separate records - what has already happened, what the screen looks like
now, and what you just changed your mind about - and cancels only the third.

So each step is a record with a state machine:

    propose -> approve -> fire -> done
                  |         |
                  +-> cancel (revision)  +-> stale (drift, re-locate)

`done` records are history and survive a revision. Only the one pending record
dies. Typing tracks how much of the string already landed, so an interrupt
leaves the half-typed text in the box instead of fighting it.
"""

from __future__ import annotations

import dataclasses
import itertools
import threading
import time
from typing import Optional

PROPOSE, APPROVE, FIRE, DONE, CANCEL, STALE = (
    "propose", "approve", "fire", "done", "cancel", "stale",
)
TERMINAL = (DONE, CANCEL, STALE)

_counter = itertools.count(1)


class LedgerError(RuntimeError):
    pass


@dataclasses.dataclass
class Action:
    seq: int
    operation: str
    target_id: str
    label: str
    text: str = ""
    state: str = PROPOSE
    sent: int = 0            # characters of `text` actually delivered
    created: float = dataclasses.field(default_factory=time.monotonic)
    note: str = ""

    @property
    def pending(self) -> bool:
        return self.state in (PROPOSE, APPROVE, FIRE)

    @property
    def typed_rest(self) -> str:
        return self.text[self.sent:]

    def as_dict(self) -> dict:
        return {
            "seq": self.seq, "op": self.operation, "target": self.target_id,
            "label": self.label, "state": self.state, "sent": self.sent,
        }


class Ledger:
    def __init__(self) -> None:
        self.records: list = []
        self._lock = threading.Lock()

    # -- lifecycle -------------------------------------------------------
    def begin(self, operation: str, target_id: str, label: str = "", text: str = "") -> Action:
        with self._lock:
            record = Action(next(_counter), operation, target_id, label, text)
            self.records.append(record)
            return record

    def _move(self, record: Action, *allowed: str) -> Action:
        if record.state not in allowed:
            raise LedgerError(f"step {record.seq}: {record.state} cannot become this")
        return record

    def approve(self, record: Action) -> Action:
        self._move(record, PROPOSE)
        record.state = APPROVE
        return record

    def fire(self, record: Action) -> Action:
        self._move(record, APPROVE)
        record.state = FIRE
        return record

    def done(self, record: Action) -> Action:
        self._move(record, FIRE)
        record.state = DONE
        return record

    def cancel(self, record: Action, note: str = "") -> Action:
        self._move(record, PROPOSE, APPROVE, FIRE)
        record.state = CANCEL
        record.note = note
        return record

    def stale(self, record: Action, drift_px: float = 0.0) -> Action:
        self._move(record, APPROVE)
        record.state = STALE
        record.note = f"drift {drift_px:.0f}px"
        return record

    # -- typing ----------------------------------------------------------
    def delta(self, record: Action, count: int = 1) -> int:
        """Record characters that really landed. Clamped to the string."""
        record.sent = max(0, min(len(record.text), record.sent + count))
        return record.sent

    def interrupt_typing(self, record: Action) -> str:
        """Stop mid-type. Whatever already landed stays; the rest is dropped."""
        if record.state == FIRE:
            record.state = DONE
            record.note = f"interrupted after {record.sent}/{len(record.text)} chars"
        return record.typed_rest

    # -- revisions -------------------------------------------------------
    def revise(self, record: Optional[Action], new_instruction: str) -> dict:
        """Kill only the pending step. Everything done stays in history."""
        cancelled = None
        if record is not None and record.pending:
            if record.state == FIRE and record.text:
                record.note = f"revised after {record.sent} chars"
            self.cancel(record, note=f"revised: {new_instruction[:60]}")
            cancelled = record
        fresh = self.begin("replan", "", label=new_instruction)
        return {"cancelled": cancelled, "replacement": fresh, "kept": self.history()}

    # -- views -----------------------------------------------------------
    def history(self) -> list:
        return [r for r in self.records if r.state == DONE]

    def pending(self) -> Optional[Action]:
        for record in reversed(self.records):
            if record.pending:
                return record
        return None

    def summary(self) -> dict:
        counts: dict = {}
        for record in self.records:
            counts[record.state] = counts.get(record.state, 0) + 1
        return counts


if __name__ == "__main__":
    led = Ledger()
    first = led.begin("click", "abc", "File menu")
    led.approve(first)
    led.fire(first)
    led.done(first)

    second = led.begin("type", "xyz", "Search box", text="lightspeed block bypass")
    led.approve(second)
    led.fire(second)
    for _ in range(5):
        led.delta(second)

    out = led.revise(second, "actually search for scramjet instead")
    print("cancelled:", out["cancelled"].state, "| kept:", [r.label for r in out["kept"]])
    print("dropped rest:", repr(second.typed_rest), "| sent prefix kept:", second.sent)
    print(led.summary())
