"""Business-idea flow: pitch ONE idea, wait for your verdict, then hand Jarvis the build.

  "find more ways to earn money" -> pitch_prompt()   Jarvis answers with one idea and starts nothing
  you: "yes" / "another" / "no"   -> verdict()       works by voice, typed, or the card buttons
  yes                             -> build_prompt()  Jarvis updates its earning code (Allow card) and starts working

Nothing here weakens the server's gates. Code changes still show an Allow card, money moves only
through the wallet's own cards, and the build prompt says so out loud.
"""

from __future__ import annotations

import re
from typing import Optional

_ASK = re.compile(
    r"\b(?:(?:find|think of|come up with|give me|get me|show me|look for|search for|got any)\s+(?:me\s+)?(?:some\s+|any\s+|a few\s+|more\s+|new\s+|other\s+)*"
    r"(?:ways?|ideas?|ways? and ideas?)\s+(?:for me\s+)?(?:to|of)\s+(?:earn|make|get)\s+(?:some\s+|more\s+|extra\s+)?(?:money|cash|income)"
    r"|(?:start|begin|launch|build|create)\s+(?:me\s+)?(?:a|my)\s+(?:own\s+|new\s+)?(?:business|company|side hustle|startup)"
    r"|(?:business|side hustle|startup|money|income)\s+ideas?"
    r"|(?:side hustles?|passive income)"
    r"|make\s+me\s+(?:some\s+)?(?:money|cash)"
    r"|(?:earn|make)\s+(?:me\s+)?(?:some\s+|more\s+|extra\s+)?(?:money|cash))\b", re.I)
_PAST = re.compile(r"^(?:did|have|has|how much|how many|what did|when did|why did)\b|\b(?:tax|taxes|llc)\b", re.I)

_YES = re.compile(r"^(?:yes|yeah|yep|yup|sure|ok(?:ay)?|do it|go|go ahead|build it|let'?s do it|let'?s go|i (?:like|love) (?:it|that|this)|"
                  r"sounds good|that works|start it|start working|make it happen)(?:\s+(?:please|jarvis|build it|do it|now))*$", re.I)
_ANOTHER = re.compile(r"^(?:another(?: one| idea)?|next(?: one| idea)?|something else|different one|try again|"
                      r"give me (?:another|a different|something else)|(?:i )?(?:don'?t|do not) like (?:it|that|this)(?:.*)?|not (?:really|feeling it)|"
                      r"what else(?: you got)?|more ideas?)$", re.I)
_NO = re.compile(r"^(?:no|nope|nah|cancel|forget it|never ?mind|stop|not now|skip|drop it)(?:\s+thanks?)?$", re.I)


def _norm(text: str) -> str:
    t = re.sub(r"^(?:hey |ok |okay )?jarvis[,\s]+", "", (text or "").strip().lower())
    return re.sub(r"[^\w' ]+", "", t).strip()


def is_business_request(text: str) -> bool:
    t = (text or "").strip()
    return bool(t) and len(t) < 200 and bool(_ASK.search(t)) and not _PAST.search(t)


def verdict(text: str) -> Optional[str]:
    """'yes', 'another' or 'no' for a reply to a pitch; None means it was something else."""
    t = _norm(text)
    if _YES.match(t):
        return "yes"
    if _ANOTHER.match(t):
        return "another"
    if _NO.match(t):
        return "no"
    return None


def pitch_prompt(passed_on: list, strict: bool = False) -> str:
    skip = ("\nIdeas I already passed on, so do not repeat them or close variations:\n- " + "\n- ".join(passed_on[-6:])) if passed_on else ""
    return (
        "Find me a new way to earn money. Use what you know about me, my skills and time, and what your earning journal "
        "says worked or failed. Search the web if you need to.\n"
        "Give me exactly ONE concrete business idea I can start now for $0 to $20. It must be legal and honest: no spam, "
        "no scams, no income guarantees, nothing that needs my ID or paid ads.\n"
        "Format, short and plain:\n"
        "Name:\nWhat it is:\nWho pays and why:\nStart-up cost:\nThe first 3 steps YOU will do yourself:\n"
        "Realistic first month, as a range, and what could go wrong:\n"
        "IMPORTANT: only pitch it. Do NOT start anything, do not change any code, and do not call find_ways_to_earn, "
        "improve_earning or any other tool that does work. Answer in text. I will tell you if I like it." + skip
        + (_STRICT if strict else ""))


_STRICT = (
    "\nYour last answer was not a pitch. Ignore the conversation so far, including any praise, small talk or status "
    "update. Reply with ONLY the six labelled lines, starting with 'Name:' on the very first line, and nothing before "
    "or after them. No greeting, no commentary.")

# label -> pattern; a label counts when it starts a line (markdown bold, bullets and numbering allowed)
_LABELS = {
    "name": r"name",
    "what": r"what it is",
    "who": r"who pays(?: and why)?",
    "cost": r"start-?\s?up cost",
    "steps": r"(?:the )?first (?:3|three) steps(?: you will do yourself| i will do yourself)?",
    "month": r"realistic first month",
}


def _has(text: str, label: str) -> bool:
    return bool(re.search(r"^[\s>*#_\-\d.)]*" + _LABELS[label] + r"[^:\n]{0,60}:", text, re.I | re.M))


def looks_like_pitch(text: str) -> bool:
    """True only when the reply is an actual pitch: a Name line with content, plus at least 4 of the 5 other sections."""
    t = (text or "").strip()
    if len(t) < 120:
        return False
    m = re.search(r"^[\s>*#_\-\d.)]*name[^:\n]{0,20}:[ \t*_]*(\S.*)", t, re.I | re.M)
    if not m or len(m.group(1).strip(" *_")) < 2:
        return False
    return sum(_has(t, k) for k in ("what", "who", "cost", "steps", "month")) >= 4


def build_prompt(idea: str) -> str:
    return (
        "I like this idea. Do it.\n\n" + idea.strip() + "\n\n"
        "1) If your earning code needs a change to support this, use your improve_earning tool so I get the Allow card "
        "showing exactly what changes. I decide on that card.\n"
        "2) Then start working: do the first steps you listed with your own tools (site, store, outreach, research), and run "
        "an earn cycle focused on this idea.\n"
        "3) Never move or spend my money, never create accounts past a CAPTCHA or with my ID, phone or payment details, "
        "and ask me with an approval card before anything irreversible.\n"
        "Tell me what you did after each step, plainly, including anything that failed.")


def idea_title(idea: str) -> str:
    m = re.search(r"name\s*[:\-]\s*\**\s*(.+)", idea, re.I)
    first = (m.group(1) if m else (idea.strip().splitlines() or [""])[0]).strip(" *#:-")
    return first[:80] or "that idea"
