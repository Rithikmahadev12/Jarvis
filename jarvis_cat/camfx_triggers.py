"""Spoken "when I <trigger>, do <thing>" rules, armed with a real expiry clock.

A rule is never permanent. It is armed with an expiry, it fires once, the effect
plays out, and it disarms itself. "For one minute" and "just one snap" both mean
one shot; only an explicit "keep doing it" makes it repeat while armed.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

TRIGGERS = ("snap", "box", "clap")
IRON_MAN = re.compile(r"\b(iron[\s-]?man|suit of armour|armour|armor|gauntlet|endgame)\b", re.I)
STOP_RE = re.compile(
    r"\b(?:stop|cancel|kill|end|turn off|get rid of)\b.{0,24}"
    r"\b(?:snap|camera|cam|effect|fx|armour|armor|suit|box|thing)\b", re.I)

_TRIGGER_PATTERNS = (
    ("snap", re.compile(r"\b(?:if|when|whenever|the moment)\s+(?:i|my|you see me)\s+snap\b", re.I)),
    ("snap", re.compile(r"\bif i (?:click|snap) my fingers?\b", re.I)),
    ("snap", re.compile(r"\b(?:just\s+)?(?:one|a single)\s+(?:snap|finger snap)\b", re.I)),
    ("box", re.compile(r"\b(?:if|when|whenever)\s+i\s*(?:'m| am|m)?\s*(?:a\s+)?(?:go(?:nna|ing to)?\s+)?(?:draw|make|draws|drew|pull)\b[^.\n]{0,24}\bbox\b", re.I)),
    ("box", re.compile(r"\b(?:i'?ma|im gonna|i am going to)\s+draw\b[^.\n]{0,24}\bbox\b", re.I)),
    ("clap", re.compile(r"\b(?:if|when|whenever)\s+i\s+clap\b", re.I)),
)

_UNIT_S = {"second": 1.0, "sec": 1.0, "s": 1.0, "minute": 60.0, "min": 60.0, "hour": 3600.0, "hr": 3600.0}
_WORD_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
             "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _duration(text: str) -> tuple[float, bool]:
    """(seconds the rule stays armed, is it one-shot). Default 60 s, always one-shot here."""
    one_shot = True or bool(re.search(r"\b(?:just|only|one|a single)\s+(?:one\s+)?(?:snap|time|shot|go)\b", text, re.I)
                    or re.search(r"\b(?:then|after(?:wards| that)?|and then)\s+(?:remove|take (?:it|that) off|stop)", text, re.I))
    m = re.search(r"\bfor\s+(?:(\d+)|(a|an|one|two|three|four|five|six|seven|eight|nine|ten))\s*"
                  r"(second|sec|minute|min|hour|hr)s?\b", text, re.I)
    if m:
        n = int(m.group(1)) if m.group(1) else _WORD_NUM.get((m.group(2) or "").lower(), 1)
        return max(1.0, min(3600.0, n * _UNIT_S[m.group(3).lower()])), one_shot
    if re.search(r"\bfor\s+(?:one|a|single)\s+snap\b", text, re.I):
        return 10.0, True
    return 60.0, True


def _place(text: str) -> str:
    """The place a drawn box should become. Empty when the sentence names none."""
    m = re.search(r"\b(?:box|square|rectangle|area|region)\b[^.\n]{0,30}?"
                  r"\b(?:is|be|becomes|makes? it|make it|turns? into|shows?|showing|gets? replaced (?:by|with))\s+"
                  r"(?P<p>[^.!\n]{2,42})", text, re.I)
    if not m:
        m = re.search(r"\b(?:inside|in)\s+(?:that|the)\s+(?:box|square|rectangle)\b[^.\n]{0,16}?"
                      r"\b(?:is|shows?)\s+(?P<p>[^.!\n]{2,42})", text, re.I)
    if not m:
        return ""
    place = re.split(r"\b(?:just|then|after|and|for|please|so)\b", m.group("p"), maxsplit=1)[0]
    place = place.strip(" .,!\"'")
    if not place:
        return ""
    return place if not place.islower() else place.title()


def _action(text: str, trigger: str) -> tuple[str, str]:
    if IRON_MAN.search(text):
        return "ironman_snap", ""
    if trigger == "box":
        place = _place(text)
        if place:
            return "region_plate", place
        return "region_plate", "the bahamas"
    m = re.search(r"\b(?:put|make|turn|give|show|add|draw|paint)\b(?:\s+me)?\s+(?:a\s+|an\s+|the\s+)?(?P<a>[^.\n]{2,60})", text, re.I)
    return ("text", m.group("a").strip().rstrip(".,!")) if m else ("text", text.strip()[:80])


@dataclass
class Rule:
    raw: str
    trigger: str
    action: str
    subject: str = ""
    seconds: float = 60.0
    one_shot: bool = True
    effect_s: float = 2.6
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    armed_at: float = 0.0
    expires_at: float = 0.0
    fired_at: float = 0.0
    fires: int = 0

    def expired(self, now: float) -> bool:
        return now >= self.expires_at

    def spent(self) -> bool:
        return self.one_shot and self.fires > 0

    def describe(self) -> str:
        what = {"ironman_snap": "the Endgame armour snap",
                "region_plate": f"{self.subject or 'that'} in the box",
                }.get(self.action, self.subject or self.action)
        return f"{what} when you {self.trigger}"


def parse_rule(text: str, now: Optional[float] = None) -> Optional[Rule]:
    """Turn a spoken sentence into an armed Rule, or None if it is not a rule."""
    clean = " ".join((text or "").split())
    if not clean or len(clean) > 400:
        return None
    trigger = ""
    for kind, pattern in _TRIGGER_PATTERNS:
        if pattern.search(clean):
            trigger = kind
            break
    if not trigger:
        return None
    seconds, one_shot = _duration(clean)
    action, subject = _action(clean, trigger)
    now = time.monotonic() if now is None else now
    effect = 2.6 if action == "ironman_snap" else (1.4 if action == "region_plate" else 2.0)
    return Rule(clean, trigger, action, subject, seconds, one_shot, effect,
                armed_at=now, expires_at=now + seconds)


def is_stop(text: str) -> bool:
    return bool(STOP_RE.search(" ".join((text or "").split())))


class ArmStore:
    """Holds armed rules. The clock is passed in, so the tests can run on a fake one."""

    def __init__(self, max_rules: int = 6, max_effect_s: float = 6.0) -> None:
        self.rules: dict[str, Rule] = {}
        self.max_rules = max_rules
        self.max_effect_s = max_effect_s
        self.fired: list[Rule] = []       # recently fired, kept for the effect window

    def arm(self, rule: Rule) -> Rule:
        live = [r for r in self.rules.values() if not r.spent()]
        while len(live) >= self.max_rules:
            self.rules.pop(live.pop(0).id, None)
        self.rules[rule.id] = rule
        return rule

    def tick(self, now: float) -> list[Rule]:
        """Drop expired and spent rules, and finished effects. Returns what went."""
        gone = [r for r in self.rules.values() if r.expired(now) or r.spent()]
        for r in gone:
            self.rules.pop(r.id, None)
        self.fired = [r for r in self.fired if now - r.fired_at <= min(self.max_effect_s, r.effect_s) + 0.5]
        return gone

    def fire(self, trigger: str, now: float, min_confidence: float = 0.0,
             confidence: float = 1.0) -> Optional[Rule]:
        self.tick(now)
        for r in list(self.rules.values()):
            if r.trigger != trigger or confidence < min_confidence:
                continue
            r.fires += 1
            r.fired_at = now
            if r.one_shot:
                pass                     # tick() removes it on the next pass
            self.fired.append(r)
            return r
        return None

    def burst(self, now: float) -> list[Rule]:
        """Rules whose effect is still playing (armour stays on for `effect_s`)."""
        self.tick(now)
        return [r for r in self.fired if now - r.fired_at <= r.effect_s]

    def live(self, now: Optional[float] = None) -> list[Rule]:
        now = time.monotonic() if now is None else now
        return [r for r in self.rules.values() if not r.expired(now) and not r.spent()]

    def clear(self) -> None:
        self.rules.clear()
        self.fired.clear()

    def describe(self, now: Optional[float] = None) -> str:
        now = time.monotonic() if now is None else now
        live = self.live(now)
        if not live:
            return "nothing armed on the camera"
        bits = []
        for r in live[:3]:
            left = max(0, int(round((r.expires_at - now) / 60.0))) if r.expires_at - now >= 60 else max(0, int(r.expires_at - now))
            unit = "min" if r.expires_at - now >= 60 else "s"
            bits.append(f"{r.describe()} ({left}{unit})")
        return "; ".join(bits)
