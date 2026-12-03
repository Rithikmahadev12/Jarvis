"""On-demand overlay widgets: what you ask for becomes a spec, the spec becomes a window.

No Qt in here. Three jobs:

  parse_widget_request("show me a counter for every chest i open")  -> spec dict, or None
  parse_widget_command("plus one") / ("close the chest counter")    -> (verb, hint), or None
  normalize(spec)                                                   -> a clean spec, or None

A spec is plain data, never code:

  {"kind": "counter" | "timer" | "stopwatch" | "checklist" | "note",
   "title": "Chests opened", "value": 0, "step": 1, "goal": None,
   "seconds": 300, "items": ["a", "b"], "text": "...", "hotkey": "f8", "color": "#6ee7b7"}

Requests the local parser cannot read go to the server (/api/cat/widget), which answers with the same
spec shape. Whatever comes back is run through normalize(), so a model can only ever pick from the five
kinds above. It cannot make a window run anything.
"""

from __future__ import annotations

import json
import re
from typing import Optional

KINDS = ("counter", "timer", "stopwatch", "checklist", "note")
MAX_TITLE, MAX_TEXT, MAX_ITEMS, MAX_ITEM_LEN = 40, 600, 12, 60
MAX_SECONDS = 24 * 3600
PALETTE = ("#6ee7b7", "#7dd3fc", "#fcd34d", "#f9a8d4", "#c4b5fd", "#fdba74")

# ------------------------------------------------------------------ hotkeys
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
_NAMED_VK = {
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26,
    "right": 0x27, "down": 0x28, "insert": 0x2D, "delete": 0x2E, "add": 0x6B, "plus": 0x6B,
    "subtract": 0x6D, "minus": 0x6D, "multiply": 0x6A, "divide": 0x6F,
    "space": 0x20, "tab": 0x09, "backspace": 0x08, "enter": 0x0D,
}
_MOD_NAMES = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT,
              "win": MOD_WIN, "windows": MOD_WIN}


def parse_hotkey(text: str) -> Optional[tuple]:
    """'ctrl+alt+f1' -> (modifiers, virtual-key code). None if it is not a key we can register."""
    parts = [p for p in re.split(r"[\s+\-]+", (text or "").strip().lower()) if p]
    if not parts:
        return None
    mods, key = 0, None
    for p in parts:
        if p in _MOD_NAMES:
            mods |= _MOD_NAMES[p]
        elif key is None:
            key = p
        else:
            return None
    if key is None:
        return None
    m = re.fullmatch(r"f(\d{1,2})", key)
    if m and 1 <= int(m.group(1)) <= 24:
        return mods, 0x70 + int(m.group(1)) - 1
    m = re.fullmatch(r"(?:num|numpad)(\d)", key)
    if m:
        return mods, 0x60 + int(m.group(1))
    if re.fullmatch(r"[a-z]", key):
        return (mods, ord(key.upper())) if mods else None       # a bare letter would break typing
    if re.fullmatch(r"\d", key):
        return (mods, ord(key)) if mods else None
    if key in _NAMED_VK:
        return mods, _NAMED_VK[key]
    return None


def canonical_hotkey(text: str) -> Optional[str]:
    """Stable spelling for storing and comparing: 'Ctrl + Alt + F1' -> 'ctrl+alt+f1'."""
    parsed = parse_hotkey(text)
    if not parsed:
        return None
    parts = [t for t, bit in (("ctrl", MOD_CONTROL), ("alt", MOD_ALT), ("shift", MOD_SHIFT), ("win", MOD_WIN))
             if parsed[0] & bit]
    key = re.split(r"[\s+\-]+", text.strip().lower())[-1]
    return "+".join(parts + [key])


def default_hotkey(taken: set) -> Optional[str]:
    """First free Ctrl+Alt+F1..F8. Chosen so it never steals a bare key from a game."""
    for n in range(1, 9):
        hk = f"ctrl+alt+f{n}"
        if hk not in taken:
            return hk
    return None


def with_shift(hotkey: str) -> Optional[str]:
    """The 'go down' twin of a hotkey. None if it already uses Shift."""
    parsed = parse_hotkey(hotkey)
    if not parsed or parsed[0] & MOD_SHIFT:
        return None
    parts = hotkey.lower().split("+")
    return "+".join(["shift"] + parts) if len(parts) == 1 else "+".join(parts[:-1] + ["shift", parts[-1]])


# ------------------------------------------------------------------ normalize
def _clip(text, n: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:n]


def _int(value, default: int, lo: int, hi: int) -> int:
    try:
        return min(max(int(float(value)), lo), hi)
    except (TypeError, ValueError):
        return default


def normalize(spec) -> Optional[dict]:
    """Make any dict into a safe spec, or None. Unknown keys are dropped, numbers clamped, text clipped."""
    if not isinstance(spec, dict):
        return None
    kind = str(spec.get("kind") or "").strip().lower()
    kind = {"tally": "counter", "tracker": "counter", "count": "counter", "todo": "checklist",
            "list": "checklist", "countdown": "timer", "clock": "stopwatch"}.get(kind, kind)
    if kind not in KINDS:
        return None
    out: dict = {"kind": kind, "title": _clip(spec.get("title"), MAX_TITLE) or kind.capitalize()}
    color = str(spec.get("color") or "")
    out["color"] = color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else PALETTE[0]
    hk = canonical_hotkey(str(spec.get("hotkey") or "")) if spec.get("hotkey") else None
    out["hotkey"] = hk
    if kind == "counter":
        out["value"] = _int(spec.get("value"), 0, -999999, 999999)
        out["step"] = _int(spec.get("step"), 1, 1, 1000)
        goal = spec.get("goal")
        out["goal"] = _int(goal, 0, 1, 999999) if goal not in (None, "", 0, "0") else None
    elif kind == "timer":
        out["seconds"] = _int(spec.get("seconds"), 300, 1, MAX_SECONDS)
    elif kind == "checklist":
        items = spec.get("items")
        items = items if isinstance(items, list) else []
        clean = [_clip(i.get("text") if isinstance(i, dict) else i, MAX_ITEM_LEN) for i in items][:MAX_ITEMS]
        clean = [c for c in clean if c]
        if not clean:
            return None
        done = {int(i) for i in (spec.get("done") or []) if str(i).isdigit() and int(i) < len(clean)}
        out["items"], out["done"] = clean, sorted(done)
    elif kind == "note":
        out["text"] = _clip(spec.get("text"), MAX_TEXT)
        if not out["text"]:
            return None
    geom = spec.get("geom")
    if isinstance(geom, (list, tuple)) and len(geom) == 4:
        try:
            out["geom"] = [int(g) for g in geom]
        except (TypeError, ValueError):
            pass
    return out


def extract_json(text: str) -> Optional[dict]:
    """Pull the first JSON object out of a model reply, even inside a code fence or after chatter."""
    if not text:
        return None
    t = re.sub(r"```(?:json)?", "", str(text))
    start = t.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(t)):
            depth += (t[i] == "{") - (t[i] == "}")
            if depth == 0:
                try:
                    obj = json.loads(t[start:i + 1])
                    if isinstance(obj, dict):
                        return obj
                except ValueError:
                    pass
                break
        start = t.find("{", start + 1)
    return None


# ------------------------------------------------------------------ local request parser
_VERB = r"(?:show|bring up|pull up|put up|make|build|give|create|add|start|set up|set|open|spawn|throw up|display|pin|put)"
_LEAD = re.compile(r"^(?:(?:hey|ok|okay|yo)\s+)?(?:jarvis|cat)?[,\s]*"
                   r"(?:(?:please|pls|can you|could you|would you|will you|i want|i need|i wanna|"
                   r"i'd like|let's|lets|now)\s+)*", re.I)
_IRREGULAR = {"find": "found", "get": "got", "win": "won", "take": "taken", "hit": "hit", "lose": "lost",
              "see": "seen", "build": "built", "run": "run", "break": "broken", "make": "made",
              "kill": "killed", "die": "died", "open": "opened", "loot": "looted", "land": "landed",
              "eliminate": "eliminated", "collect": "collected", "pick": "picked", "drop": "dropped"}
_SECONDS = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
            "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60, "h": 3600, "hr": 3600, "hour": 3600,
            "hours": 3600}
_HOTKEY_RE = re.compile(r"\b(?:on|with|to|using|bind(?:ed)?\s+to|hotkey|key)\s+(?:the\s+)?(?:key\s+)?"
                        r"(?P<k>f(?:[1-9]|1[0-2])|num(?:pad)?\s?\d|page\s?up|page\s?down)\b", re.I)
_NOT_A_TALLY = (r"\b(?:packages?|parcels?|orders?|flights?|deliver\w*|shipments?|expenses?|spending|calories|steps|"
                r"habits?|budgets?|stocks?|investments?|emails?|messages|bills|payments?|taxes|bus|train|uber|ride)\b")
_PIC_REQUEST = re.compile(r"\b(?:pictures?|photos?|images?|pics?)\b", re.I)


def _strip_lead(text: str) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip().lower()).strip(" .!?,;:")
    prev = None
    while prev != t:
        prev, t = t, _LEAD.sub("", t, count=1).strip(" ,")
    return t


def _past(verb: str) -> str:
    v = verb.lower()
    if v in _IRREGULAR:
        return _IRREGULAR[v]
    if v.endswith("e"):
        return v + "d"
    if re.search(r"[^aeiou][aeiou][bdgklmnprt]$", v):
        return v + v[-1] + "ed"
    return v + "ed"


def _plural(noun: str) -> str:
    n = noun.strip()
    if not n or n.endswith("s"):
        return n
    if re.search(r"(?:ch|sh|x|z)$", n):
        return n + "es"
    if re.search(r"[^aeiou]y$", n):
        return n[:-1] + "ies"
    return n + "s"


def _title_for(phrase: str) -> str:
    """'every chest i open' -> 'Chests opened'. 'my kills' -> 'Kills'. Falls back to the phrase itself."""
    p = re.sub(r"\b(?:the|my|our|a|an|of|for|on|total)\b", " ", phrase.lower())
    p = re.sub(r"\s+", " ", p).strip()
    m = re.match(r"^(?:every|each)\s+(?P<noun>[a-z' -]+?)\s+(?:i|we|you)\s+(?:'ve\s+)?(?P<verb>[a-z]+)$", p)
    if m:
        noun = m.group("noun").strip()
        verb = m.group("verb")
        return f"{_plural(noun)} {_past(verb)}".capitalize()
    m = re.match(r"^(?:every|each)\s+(?P<noun>[a-z' -]+)$", p)
    if m:
        return _plural(m.group("noun").strip()).capitalize()
    return (p or "Counter").capitalize()


def _hotkey_in(text: str) -> tuple:
    m = _HOTKEY_RE.search(text)
    if not m:
        return text, None
    key = re.sub(r"\s+", "", m.group("k").lower())
    return (text[:m.start()] + " " + text[m.end():]).strip(), canonical_hotkey(key)


def _seconds_from(text: str) -> Optional[int]:
    total, found = 0, False
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", text):
        total += float(num) * _SECONDS[unit]
        found = True
    if not found:
        m = re.search(r"\b(\d+)\s*(?:and a half\s*)?(?:minute|min)", text)
        if m:
            total, found = int(m.group(1)) * 60, True
    return int(total) if found and total >= 1 else None


def _split_items(text: str) -> list:
    parts = re.split(r"\s*(?:,|;|\band\b|\bthen\b)\s*", text)
    return [p.strip(" .") for p in parts if p.strip(" .")]


def parse_widget_request(text: str) -> Optional[dict]:
    """Turn a spoken or typed request for a widget into a spec. None means: not clearly a widget request."""
    t = _strip_lead(text)
    if not t or len(t) > 240 or _PIC_REQUEST.search(t):
        return None
    t, hotkey = _hotkey_in(t)
    goal = None
    gm = re.search(r"\b(?:up to|to a goal of|goal of|out of|until|till|target of)\s+(\d{1,6})\b", t)
    if gm:
        goal = int(gm.group(1))
        t = (t[:gm.start()] + " " + t[gm.end():]).strip()

    # --- timer / stopwatch
    if re.search(r"\b(?:timer|countdown)\b", t):
        secs = _seconds_from(t)
        if secs:
            before = re.split(r"\b(?:timer|countdown)\b", t)[0]
            before = re.sub(r"\d+(?:\.\d+)?\s*[a-z]*", " ", before)
            before = re.sub(rf"\b(?:{_VERB}|me|a|an|the|my|new|and)\b", " ", before)
            before = re.sub(r"\s+", " ", before).strip()
            title = f"{before} timer" if before else "Timer"
            return normalize({"kind": "timer", "seconds": secs, "title": title.capitalize(), "hotkey": hotkey})
    m = re.match(rf"^(?:{_VERB}\s+)?(?:me\s+)?(?:a\s+|an\s+|the\s+)?(?:stopwatch|stop watch)\b", t)
    if m:
        return normalize({"kind": "stopwatch", "title": "Stopwatch", "hotkey": hotkey})

    # --- checklist
    m = re.match(rf"^(?:{_VERB}\s+)?(?:me\s+)?(?:a\s+|an\s+|the\s+)?(?:check ?list|to-?do list|todo list|task list)"
                 r"(?:\s+(?:for|of|with|called|:))?\s*(?P<items>.*)$", t)
    if m:
        items = _split_items(m.group("items"))
        if items:
            return normalize({"kind": "checklist", "title": "Checklist", "items": items})
        return None

    # --- note
    m = re.match(rf"^(?:{_VERB}\s+)?(?:me\s+)?(?:a\s+|an\s+|the\s+)?(?:sticky note|note|reminder)\s*"
                 r"(?:that says|saying|which says|says|reading|:|for|about|to say)\s+(?P<body>.+)$", t)
    if m:
        body = m.group("body").strip(" .\"'")
        return normalize({"kind": "note", "title": "Note", "text": body[:1].upper() + body[1:]})

    # --- counter, asked as a widget: "show me a counter for every chest i open"
    m = re.match(rf"^(?:{_VERB}\s+)?(?:me\s+)?(?:a\s+|an\s+|the\s+|my\s+)?(?:resizable\s+|little\s+|small\s+|new\s+)*"
                 r"(?:(?P<pre>[a-z' ]{1,30}?)\s+)?(?:counter|tally|tracker|click counter|count)\b"
                 r"(?:\s+(?:ui|widget|overlay|panel))?(?:\s+(?:for|of|on|to track|that counts|which counts|counting|"
                 r"to count)\s+(?P<what>.+?))?(?:\s+(?:in|for|during|this)\s+(?:this\s+)?(?:game|match|round|session|stream)"
                 r"(?:\s+\w+)?)?$", t)
    if m and (m.group("what") or m.group("pre") or "counter" in t or "tally" in t or "tracker" in t):
        what = (m.group("what") or "").strip()
        pre = (m.group("pre") or "").strip()
        if pre in {"a", "an", "the", "my", "me", "resizable", "new", "little", "small"}:
            pre = ""
        if what:
            title = _title_for(what)
        elif pre and not re.fullmatch(rf"{_VERB}|me", pre):
            title = _plural(pre).capitalize()
        else:
            title = "Counter"
        return normalize({"kind": "counter", "title": title, "goal": goal, "hotkey": hotkey})

    # --- counter, asked as a verb: "count every chest i open", "keep track of my kills"
    m = re.match(r"^(?:start\s+)?(?:count|counting|keep count of|keep track of|track|tally)\s+"
                 r"(?P<what>(?:every|each|my|how many|the number of)\s+.+)$", t)
    if m:
        what = re.sub(r"^(?:how many|the number of)\s+", "every ", m.group("what"))
        if what.startswith("my "):                       # "my kills" is a tally; "my package" is not
            last = what.split()[-1]
            if not last.endswith("s") or re.search(_NOT_A_TALLY, what):
                return None
        what = re.sub(r"\s+(?:i|we)\s+(?:have\s+)?(?P<v>[a-z]+)$",
                      lambda mm: f" i {mm.group('v')}", what)
        return normalize({"kind": "counter", "title": _title_for(what), "goal": goal, "hotkey": hotkey})
    return None


def looks_like_widget_request(text: str) -> bool:
    """Wide net. True means 'worth asking the server to design it' when the local parser could not."""
    t = _strip_lead(text)
    if not t or len(t) > 300 or _PIC_REQUEST.search(t):
        return False
    return bool(re.search(r"\b(widget|overlay|hud|counter|tally|tracker|timer|stopwatch|checklist|scoreboard|"
                          r"dashboard|panel|gauge|cheat sheet|sticky note)\b", t)
                and re.search(rf"\b{_VERB}\b|\bi want\b|\bi need\b|\bgive me\b|\bwith\b", t))


# ------------------------------------------------------------------ commands on existing widgets
_NOUN = r"(?:counter|tally|tracker|timer|stopwatch|checklist|list|note|widget|overlay)s?"


def parse_widget_command(text: str) -> Optional[tuple]:
    """('inc'|'dec'|'reset'|'close'|'close_all', hint). hint is a word like 'chest' that picks the widget."""
    t = _strip_lead(text)
    if not t or len(t) > 100:
        return None
    if re.match(rf"^(?:close|remove|clear|dismiss|hide|get rid of|delete)\s+(?:all|every|all of)\s*(?:the\s+|my\s+)?"
                rf"(?:{_NOUN}|ui|overlays?|widgets?)?\s*$", t) or re.match(rf"^clear\s+(?:the\s+)?(?:screen|overlays?)$", t):
        return "close_all", ""
    m = re.match(rf"^(?:close|remove|dismiss|get rid of|delete|kill)\s+(?:the\s+|my\s+)?(?P<hint>[a-z' ]*?)\s*{_NOUN}$", t)
    if m:
        return "close", m.group("hint").strip()
    m = re.match(rf"^(?:reset|restart|zero|clear)\s+(?:the\s+|my\s+)?(?P<hint>[a-z' ]*?)\s*(?:{_NOUN})?$", t)
    if m and (m.group("hint") or re.search(_NOUN, t)):
        hint = m.group("hint").strip()
        if hint in {"it", "that", "this", "everything", "all"}:
            hint = ""
        return "reset", hint
    m = re.match(r"^(?:plus one|add one|one more|\+\s?1|count (?:it|that|this|one)|tick|up one|"
                 r"add (?:a )?(?:point|count))(?:\s+(?:to|on|for)\s+(?:the\s+)?(?P<hint>[a-z' ]+?))?$", t)
    if m:
        return "inc", (m.group("hint") or "").replace("counter", "").strip()
    m = re.match(r"^(?:minus one|subtract one|take one off|undo(?: that)?|down one|\-\s?1|remove one)"
                 r"(?:\s+(?:from|on|for)\s+(?:the\s+)?(?P<hint>[a-z' ]+?))?$", t)
    if m:
        return "dec", (m.group("hint") or "").replace("counter", "").strip()
    return None


# ------------------------------------------------------------------ small pure helpers the windows use
def fmt_time(seconds: float, tenths: bool = False) -> str:
    """75 -> '1:15', 3725 -> '1:02:05'. Rounds up so a countdown never shows 0:00 while time is left."""
    s = max(0.0, float(seconds))
    whole = int(s) if tenths else int(-(-s // 1))
    h, rem = divmod(whole, 3600)
    m, sec = divmod(rem, 60)
    base = f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"
    return base + (f".{int((s % 1) * 10)}" if tenths else "")


def match_hint(title: str, hint: str) -> bool:
    """'chest' matches 'Chests opened'. Empty hint matches everything. Plural and case do not matter."""
    words = [w[:-1] if w.endswith("s") and len(w) > 3 else w for w in re.findall(r"[a-z0-9']+", (hint or "").lower())]
    if not words:
        return True
    hay = re.sub(r"s\b", "", (title or "").lower())
    return all(w in hay for w in words)
