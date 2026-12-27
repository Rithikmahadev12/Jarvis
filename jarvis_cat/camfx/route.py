"""A spoken or typed sentence, turned into one camera-effects command.

Recognition lives here, away from the Qt glue, so the exact phrases can be tested
without a GUI. Order matters: "stop camera effects" must not read as a start,
"for the next two snaps" must not read as a snap, and a bare "snap" must be a snap
whether or not the mode is already running — that last one is the whole point,
because a snap is also how you wake the mode up.

Only "use <effect>" is fussy, because its verb is shared with ordinary things
("play music", "run a check"): it acts on its own only when the sentence names an
effect that exists, and otherwise while the mode is running.

A sentence that is not a command here may still be a rule ("when i snap, ...");
that is triggers.parse_rule's job, not this one's.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

START, STOP, SNAP, USES, MAKE, USE, NEXT, GO, DISCARD = (
    "start", "stop", "snap", "uses", "make", "use", "next", "go", "discard")

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
           "seven": 7, "eight": 8, "nine": 9, "ten": 10, "a": 1, "an": 1}

ALIASES = {"iron man": "endgame_snap", "ironman": "endgame_snap", "endgame": "endgame_snap",
           "the snap": "endgame_snap", "dust": "endgame_snap", "avengers": "endgame_snap"}


@dataclass(frozen=True)
class Command:
    kind: str
    value: str = ""
    count: int = 0


_START = re.compile(
    r"\b(?:start|turn on|enable|open|begin|switch on)\b[^.\n]{0,20}"
    r"\b(?:camera|cam)\s*(?:fx|effects)\b"
    r"|\b(?:camera|cam)\s*(?:fx|effects)\s*(?:on|up|please)\b"
    r"|\bstart effects\b|\beffects camera\b|\beffects mode\b"
    r"|^(?:camera|cam)\s*(?:fx|effects)[.!]?$", re.I)

_STOP = re.compile(
    r"\b(?:stop|cancel|kill|end|turn off|switch off|disable|get rid of|drop)\b[^.\n]{0,24}"
    r"\b(?:camera|cam|camfx)\b|\beffects off\b|\bcamera off\b"
    r"|\b(?:stop|kill|end)\b[^.\n]{0,16}\b(?:effects|fx)\b"
    r"|^(?:stop|off|cancel)[.!]?$", re.I)

_USES = re.compile(
    r"\b(?:for the next|next|only|just)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|a|an)\s+snaps?\b"
    r"|(\d+|two|three|four|five|six|seven|eight|nine|ten)\s+(?:more\s+)?snaps?\b", re.I)

_SNAP = re.compile(
    r"^(?:snap|snap now|snap please|snap it|do a snap|do the snap|take a snap|"
    r"snap your fingers|snap your finger|snap fingers|snap my fingers|finger snap)[.!]?$"
    r"|\bjarvis,?\s+snap\b", re.I)

_MAKE = re.compile(r"\b(?:make|create|build|new)\b.*?\beffect\b(?:\s+(?:where|that|which|with|of)\b)?(.*)$", re.I)
_USE = re.compile(r"\b(?:use|run|play|try|preview|pick|choose)\b(?:\s+the)?(?:\s+effect)?\s+(.+?)(?:\s+effect)?[.!]?$", re.I)
_NEXT = re.compile(r"\b(?:next|another|random)\b.*\beffect\b|^next$|^another$|^random effect$", re.I)
_GO = re.compile(r"^(?:go live|live|looks good|use it|keep it|send it|that one|good)[.!]?$", re.I)
_DISCARD = re.compile(r"^(?:discard|not that one|scrap it|throw it away)[.!]?$", re.I)


def _count(match: re.Match) -> int:
    word = (match.group(1) or match.group(2) or "").lower()
    if not word:
        return 1
    return int(word) if word.isdigit() else NUMBERS.get(word, 1)


def names_a_hit(said: str, known=()) -> bool:
    """True when the sentence names an effect that exists (by name, title or alias)."""
    low = " ".join((said or "").lower().split())
    if not low:
        return False
    for alias in ALIASES:
        if re.search(rf"\b{re.escape(alias)}\b", low):
            return True
    for name in known:
        for form in {str(name).lower(), str(name).lower().replace("_", " ")}:
            if form and re.search(rf"\b{re.escape(form)}\b", low):
                return True
    return False


def read(text: str, previewing: bool = False, running: bool = False, known=()) -> Command | None:
    """The command a sentence is, or None when it is not one."""
    said = " ".join((text or "").split())
    if not said or len(said) > 400:
        return None
    if _STOP.search(said) and not _START.search(said):
        return Command(STOP)
    match = _USES.search(said)
    if match:
        return Command(USES, count=_count(match))
    if _SNAP.search(said):
        return Command(SNAP)
    if previewing and _GO.match(said):
        return Command(GO)
    if previewing and _DISCARD.match(said):
        return Command(DISCARD)
    if _MAKE.search(said):
        what = _MAKE.search(said).group(1).strip(" .!")
        if what:
            return Command(MAKE, value=what)
    if _NEXT.search(said) and running:
        return Command(NEXT)
    match = _USE.search(said)
    if match and not _START.search(said) and (running or names_a_hit(said, known)):
        return Command(USE, value=match.group(1).strip(" .!"))
    if _START.search(said):
        return Command(START)
    return None
