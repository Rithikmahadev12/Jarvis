"""verify.py - independent verdict before any input is allowed to fire.

Open Skydive's paper is mostly about this: a plan is not permission. Between
"the model picked 7" and "the click lands" there are two separate questions,
and neither one may be answered by the model that made the plan.

  1. is it still there?  - re-locate the target in a frame that post-dates the
     last input. Layout moved more than DRIFT_PX -> re-locate, do not guess.
  2. is it safe?         - a second, cheaper opinion on the risk of the step.

Question 2 goes to the local Ollama box, so verification still works with the
network unplugged. If Ollama is down the answer comes from `heuristic()`, which
is deliberately biased to "pass" for harmless steps and "block" for anything
that sends, pays or deletes. Verification never blocks the run just because
it could not reach a model.
"""

from __future__ import annotations

import dataclasses
import difflib
import json
import os
import re
import urllib.error
import urllib.request
from typing import Optional

DRIFT_PX = 24.0
OLLAMA_URL = os.environ.get("JARVIS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
VERIFY_MODEL = os.environ.get("JARVIS_VERIFY_MODEL", "llama3.2:3b")
VERIFY_TIMEOUT = float(os.environ.get("JARVIS_VERIFY_TIMEOUT", "6"))

PASS, RELOCATE, BLOCK = "pass", "relocate", "block"

RISKY_VERBS = (
    "send", "submit", "pay", "buy", "purchase", "order", "checkout", "confirm",
    "delete", "remove", "publish", "deploy", "push", "commit", "merge", "upload",
    "uninstall", "format", "reset", "shutdown", "install", "overwrite",
)
SAFE_VERBS = (
    "open", "click", "focus", "scroll", "type", "select", "hover", "expand",
    "switch", "read", "copy", "show", "close", "tab",
)


@dataclasses.dataclass(slots=True)
class Verdict:
    action: str
    reason: str
    drift: float = 0.0
    source: str = "heuristic"     # "heuristic" | "ollama"
    target_id: str = ""

    @property
    def ok(self) -> bool:
        return self.action == PASS


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def locate(inventory, target):
    """Find the same control in a fresh inventory: id first, then name match."""
    if target is None:
        return None
    exact = inventory.by_id(target.id)
    if exact is not None:
        return exact

    wanted = _norm(target.name)
    best, best_score = None, 0.0
    for candidate in inventory:
        if candidate.role != target.role:
            continue
        score = difflib.SequenceMatcher(None, wanted, _norm(candidate.name)).ratio()
        if score > best_score:
            best, best_score = candidate, score
    return best if best_score >= 0.7 else None


def drift(before, after) -> float:
    if before is None or after is None:
        return float("inf")
    ax, ay = before.centre
    bx, by = after.centre
    return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5


def heuristic(operation: str, label: str) -> Verdict:
    blob = f"{operation} {label}".lower()
    risky = next((v for v in RISKY_VERBS if v in blob), "")
    if risky:
        return Verdict(BLOCK, f"risky step ({risky}) - needs an explicit yes")
    safe = next((v for v in SAFE_VERBS if v in blob), "")
    if safe:
        return Verdict(PASS, f"harmless step ({safe})")
    return Verdict(PASS, "no risk signal")


def ask_ollama(operation: str, label: str, context: str = "") -> Optional[Verdict]:
    """Second opinion from the local box. None when it is unreachable."""
    prompt = (
        "You vet one step of a desktop automation run. Answer with JSON only.\n"
        f"step: {operation}\ncontrol: {label}\ncontext: {context[:400] or 'none'}\n"
        'schema: {"action":"pass|relocate|block","reason":"<=12 words"}\n'
        "block = sends, pays, deletes, publishes or is otherwise hard to undo."
    )
    body = json.dumps(
        {
            "model": VERIFY_MODEL,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0, "num_predict": 60},
            "messages": [{"role": "user", "content": prompt}],
        }
    ).encode()
    request = urllib.request.Request(
        f"{OLLAMA_URL}/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=VERIFY_TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    except Exception:
        return None

    text = ((payload.get("message") or {}).get("content") or "").strip()
    try:
        data = json.loads(text)
    except ValueError:
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except ValueError:
            return None

    action = str(data.get("action", "")).lower().strip()
    if action not in (PASS, RELOCATE, BLOCK):
        return None
    return Verdict(action, str(data.get("reason", ""))[:120], source="ollama")


def check(
    target,
    frame_after,
    inventory_after,
    operation: str = "click",
    context: str = "",
    use_model: bool = True,
) -> Verdict:
    """Full verdict for one planned step. Relocate beats block beats pass."""
    # 1. evidence freshness is already enforced upstream, but never trust it
    if frame_after is None:
        return Verdict(RELOCATE, "no frame captured since the last input - re-locate",
                       source="gate", target_id=getattr(target, "id", ""))

    # 2. is the control still where we left it?
    fresh = locate(inventory_after, target)
    moved = drift(target, fresh)
    if fresh is None:
        return Verdict(RELOCATE, "target vanished from the new frame - re-locate",
                       drift=moved, source="gate", target_id=getattr(target, "id", ""))
    if moved > DRIFT_PX:
        return Verdict(RELOCATE, f"target moved {int(moved)} px - re-locate",
                       drift=moved, source="gate", target_id=fresh.id)

    # 3. is the step safe?
    label = getattr(target, "name", "") or ""
    if use_model:
        answer = ask_ollama(operation, label, context)
        if answer is not None:
            answer.drift = moved
            answer.target_id = fresh.id
            return answer
    answer = heuristic(operation, label)
    answer.drift = moved
    answer.target_id = fresh.id
    return answer


def ollama_up(timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


if __name__ == "__main__":
    print("labels:", heuristic("click", "Save"), heuristic("click", "Delete project"))
    print("ollama reachable:", ollama_up())
