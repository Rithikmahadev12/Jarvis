"""Things the cat does itself, on this machine, with no server round trip.

parse_action("show me pictures of a pangolin") -> Action(kind="images", ...)
run(action)                                    -> (ok, message)

Only five kinds exist: site, search, images, youtube, app. Nothing here builds a
shell string out of what you said. Queries are URL-quoted, apps come from a fixed
table (or a bare program name found on PATH), and sites open in your browser.
Anything that does not parse returns None and goes on to Jarvis as before.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import parse_qs, quote, quote_plus, urlsplit

SITES = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com",
    "gmail": "https://mail.google.com", "google maps": "https://maps.google.com",
    "maps": "https://maps.google.com", "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com", "google calendar": "https://calendar.google.com",
    "calendar": "https://calendar.google.com", "github": "https://github.com",
    "reddit": "https://www.reddit.com", "twitter": "https://x.com", "x": "https://x.com",
    "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com",
    "linkedin": "https://www.linkedin.com", "netflix": "https://www.netflix.com",
    "twitch": "https://www.twitch.tv", "amazon": "https://www.amazon.com",
    "wikipedia": "https://www.wikipedia.org", "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai", "whatsapp": "https://web.whatsapp.com",
    "discord": "https://discord.com/app", "spotify": "https://open.spotify.com",
    "stack overflow": "https://stackoverflow.com", "stackoverflow": "https://stackoverflow.com",
}

# spoken name -> program per platform. Launched by name, never through a shell string.
APPS_WIN = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe", "paint": "mspaint.exe",
    "file explorer": "explorer.exe", "explorer": "explorer.exe", "files": "explorer.exe",
    "task manager": "taskmgr.exe", "command prompt": "cmd.exe", "cmd": "cmd.exe",
    "powershell": "powershell.exe", "terminal": "wt.exe", "settings": "ms-settings:",
    "chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "firefox": "firefox",
    "spotify": "spotify", "discord": "discord", "steam": "steam", "slack": "slack",
    "vscode": "code", "vs code": "code", "visual studio code": "code", "word": "winword",
    "excel": "excel", "powerpoint": "powerpnt", "obs": "obs64",
}
APPS_MAC = {
    "notepad": "TextEdit", "calculator": "Calculator", "calc": "Calculator", "terminal": "Terminal",
    "finder": "Finder", "files": "Finder", "settings": "System Settings", "chrome": "Google Chrome",
    "google chrome": "Google Chrome", "safari": "Safari", "firefox": "Firefox", "spotify": "Spotify",
    "discord": "Discord", "slack": "Slack", "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code", "word": "Microsoft Word", "excel": "Microsoft Excel",
}
APPS_LINUX = {
    "calculator": "gnome-calculator", "terminal": "x-terminal-emulator", "files": "nautilus",
    "chrome": "google-chrome", "google chrome": "google-chrome", "firefox": "firefox",
    "spotify": "spotify", "discord": "discord", "slack": "slack", "vscode": "code",
    "vs code": "code", "settings": "gnome-control-center",
}

_LEAD = re.compile(
    r"^(?:(?:hey|ok|okay|yo)\s+)?(?:jarvis|cat)?[,\s]*"
    r"(?:(?:please|pls|can you|could you|would you|will you|i want you to|i need you to|go ahead and|"
    r"i want to|i wanna|let's|lets|now)\s+)*", re.I)
_ARTICLE = re.compile(r"^(?:a|an|the|some|any)\s+", re.I)
_DOMAIN = re.compile(r"^(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?$", re.I)
_QUESTION_LEAD = re.compile(r"^(?:how|what|why|when|where|who|which|is|are|do|does|did|can|should|tell|explain)\b", re.I)
_FILLER = {"me", "some", "a", "an", "the", "of", "for", "pictures", "picture", "photos", "photo",
           "images", "image", "pics", "pic", "show", "find", "get", "search", "look", "up", "please"}
_PIC_WORDS = r"(?:pictures?|photos?|images?|pics?)"
_DET = r"(?:(?:some|a|an|the|any|one|a few|a couple of)\s+)?"   # "a picture of", "an image of"


@dataclass(frozen=True)
class Action:
    kind: str            # site | search | images | youtube | app
    target: str          # a URL, or an app name
    label: str           # what was asked for, short, for display
    spoken: str          # what the cat says while doing it


def _clean(text: str) -> str:
    t = (text or "").strip().lower()
    t = re.sub(r"\s+", " ", t).strip(" .!?,;:")
    t = re.sub(r"\bdot\s+(com|org|net|io|gg|tv|co|ai|dev|app|edu|gov)\b", r".\1", t)
    t = re.sub(r"\s*\.\s*(com|org|net|io|gg|tv|co|ai|dev|app|edu|gov)\b", r".\1", t)
    prev = None
    while prev != t:                    # peel stacked politeness: "hey jarvis can you please ..."
        prev, t = t, _LEAD.sub("", t, count=1).strip(" ,")
    return t


def _subject(raw: str) -> str:
    raw = _ARTICLE.sub("", raw.strip(" .,'\""))
    return raw.strip()


def _meaningful(query: str) -> bool:
    words = [w for w in re.findall(r"[a-z0-9']+", query.lower()) if w not in _FILLER]
    return bool(words)


def _url_for_site(name: str) -> Optional[str]:
    name = name.strip()
    if name in SITES:
        return SITES[name]
    if _DOMAIN.match(name):
        return name if name.startswith("http") else "https://" + name
    return None


def _apps() -> dict:
    return APPS_WIN if sys.platform == "win32" else APPS_MAC if sys.platform == "darwin" else APPS_LINUX


def _youtube(q: str) -> Action:
    return Action("youtube", "https://www.youtube.com/results?search_query=" + quote_plus(q), q,
                  f"Playing {q} on YouTube")


def _images(q: str) -> Action:
    return Action("images", "https://www.google.com/search?tbm=isch&q=" + quote_plus(q), q,
                  f"Here are pictures of {q}")


def _search(q: str) -> Action:
    return Action("search", "https://www.google.com/search?q=" + quote_plus(q), q, f"Searching for {q}")


_SNOW_RE = re.compile(
    r"^(?:(?:turn|switch|put|set)\s+(?P<a>on|off)\s+(?:the\s+)?snow(?:ing)?"
    r"|(?:turn|switch|put|set)\s+(?:the\s+)?snow(?:ing)?\s+(?P<b>on|off)"
    r"|(?P<c>start|stop)\s+(?:the\s+)?snow(?:ing)?"
    r"|snow\s+(?P<d>on|off)"
    r"|(?P<e>let it snow)"
    r"|(?:make it|can you make it)\s+(?P<f>snow))$", re.I)


def _snow_intent(t: str) -> Optional[str]:
    m = _SNOW_RE.match(t.strip())
    if not m:
        return None
    word = m.group("a") or m.group("b") or m.group("c") or m.group("d")
    if word is None:
        return "on"
    return "off" if word.lower() in ("off", "stop") else "on"


_ADDR = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
_POLITE = r"^\W*(?:(?:hey|ok|okay)\s+)?(?:jarvis[,\s]+)?(?:(?:please|can you|could you)\s+)*"
_OPEN_MAIL = r"(?:open|go to)\s+(?:up\s+)?(?:my\s+)?(?:gmail|e-?mail)\s*(?:,|\band then\b|\band\b|\bthen\b)\s*"
_SEND = r"(?:(?:send|write)\s+(?:an?\s+)?(?:e-?mail|mail)\s+to|e-?mail)\s+"
_EMAIL_CMD = re.compile(rf"{_POLITE}(?:{_OPEN_MAIL})?{_SEND}(?P<to>{_ADDR})(?P<rest>.*)$", re.I | re.S)
_EMAIL_NO_ADDR = re.compile(rf"{_POLITE}{_OPEN_MAIL}{_SEND}(?P<who>\S+)", re.I)


def _email(text: str) -> Optional[Action]:
    """"email bob@x.com hi" -> send. Only words given literally are ever sent."""
    text = (text or "").strip()
    m = _EMAIL_CMD.match(text)
    if not m:
        if _EMAIL_NO_ADDR.match(text):
            return Action("need_address", "", "", "I need their full email address, like name@gmail.com. Nothing was sent.")
        return None
    to = m.group("to")
    rest = m.group("rest").lstrip(" ,.:;-").rstrip()
    rest = re.sub(r"^(?:and\s+)?(?:(?:e-?mail|say(?:ing)?|send|with (?:the )?(?:message|body))\b[\s,:]*)?", "", rest, flags=re.I)
    parts = re.match(r"^(?:with\s+)?(?:the\s+)?subject\s+(?P<s>.+?)\s+(?:and\s+)?(?:body|message|saying)\s+(?P<b>.+)$",
                     rest, re.I | re.S)
    subject, body = (parts.group("s"), parts.group("b")) if parts else (rest.split("\n")[0][:60], rest)
    # "about lunch" or "ask him..." describes a message, it is not the message
    describes = re.match(r"^(?:about|regarding|asking|ask|telling|tell|that|explaining|to)\b", body, re.I)
    extra = re.search(_ADDR, rest)
    if not body or describes or extra:
        url = "https://mail.google.com/mail/?view=cm&fs=1&to=" + quote(to)
        return Action("draft", url, to, f"I opened a draft to {to} but sent nothing. To send, type: email {to} saying your message")
    url = ("https://mail.google.com/mail/?view=cm&fs=1&to=" + quote(to)
           + "&su=" + quote(subject) + "&body=" + quote(body))
    return Action("email", url, to, f"Emailing {to}")


def _foreground_title() -> str:
    import ctypes
    user32 = ctypes.windll.user32
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(user32.GetForegroundWindow(), buf, 512)
    return buf.value


def _press_ctrl_enter() -> None:
    import ctypes
    for key, flags in ((0x11, 0), (0x0D, 0), (0x0D, 2), (0x11, 2)):     # 2 = key up
        ctypes.windll.user32.keybd_event(key, 0, flags, 0)


UNSENT = "The draft to "      # how run() starts when the draft is open and still needs Send


def click_send_task(to: str) -> str:
    """What the screen model is asked to do when the keyboard shortcut could not be used."""
    return (f"A Gmail draft to {to} is open in the browser. Click its blue Send button once and change nothing "
            "else. If that draft is not on screen, click nothing and say so.")


def _is_compose(title: str, subject: str) -> bool:
    """Gmail titles a draft window "Compose Mail - ...", or "<subject> - ..." once it has a subject."""
    title, subject = title.lower(), subject.strip().lower()
    if "compose mail" in title:
        return True
    return bool(subject) and title.startswith(subject + " - ") and "gmail" in title


def send_compose(subject: str = "", title: Optional[Callable[[], str]] = None,
                 press: Optional[Callable[[], None]] = None,
                 sleep: Callable[[float], None] = time.sleep) -> bool:
    """Press Ctrl+Enter, but only while Gmail's compose window is in front. False when it never was."""
    if title is None and sys.platform != "win32":
        return False
    title, press = title or _foreground_title, press or _press_ctrl_enter
    seen, same = "", 0
    for _ in range(20):
        sleep(0.5)
        last, seen = seen, title()
        same = same + 1 if seen == last else 0
        if _is_compose(seen, subject):
            sleep(1.0)                          # let the fields finish loading
            if not _is_compose(title(), subject):
                return False
            press()
            return True
        if same >= 8 and "gmail" in seen.lower():    # loaded, but not a title we know: stop waiting
            break
    print(f"  email   : no compose window in front, last title was {seen!r}")
    return False


def parse_action(text: str) -> Optional[Action]:
    """Turn a request into a local Action, or None if it should go to Jarvis."""
    mail = _email(text)
    if mail:
        return mail
    t = _clean(text)
    if not t or len(t) > 160:
        return None

    snow = _snow_intent(t)
    if snow:
        return Action("snow", snow, "snow", "Let it snow" if snow == "on" else "Turning the snow off")

    # --- images: "show me pictures of X", "X pictures", "find images of X"
    m = re.match(rf"^(?:show|find|get|pull up|bring up|look up|search(?: for)?|display|give)\s+(?:me\s+)?{_DET}"
                 rf"{_PIC_WORDS}\s+(?:of|for|with)\s+(?P<q>.+)$", t)
    if not m:
        m = re.match(rf"^(?:show|find|get|pull up|bring up|display|give)\s+(?:me\s+)?(?P<q>.+?)\s+{_PIC_WORDS}$", t)
    if not m:
        m = re.match(rf"^{_PIC_WORDS}\s+of\s+(?P<q>.+)$", t)
    if not m and not _QUESTION_LEAD.match(t):
        m = re.match(rf"^(?P<q>[a-z0-9' .-]{{2,60}}?)\s+{_PIC_WORDS}$", t)
    if m:
        q = _subject(m.group("q"))
        if _meaningful(q) and len(q.split()) <= 8:
            return _images(q)
        return None

    # --- two-step: "open youtube and play lofi music", "go to spotify then play jazz"
    m = re.match(r"^(?:open|go to|goto|launch|start|pull up|bring up)\s+(?:the\s+)?(?P<site>youtube|spotify)"
                 r"(?:\s+(?:app|website|site))?\s*(?:,|&|\band then\b|\band\b|\bthen\b)\s*(?:then\s+)?"
                 r"(?:play|put on|search(?: for)?|find|watch|queue(?: up)?)\s+(?P<q>.+)$", t)
    if m:
        q = _subject(re.sub(r"\s+(?:on|in|from)\s+(?:youtube|spotify)$", "", m.group("q")))
        if _meaningful(q):
            if m.group("site") == "youtube":
                return _youtube(q)
            return Action("site", "https://open.spotify.com/search/" + quote(q), q, f"Searching {q} on Spotify")

    # --- youtube: "play X on youtube", "youtube X", "search youtube for X"
    m = (re.match(r"^(?:play|put on|watch|queue(?: up)?)\s+(?P<q>.+?)\s+(?:on|in|from)\s+youtube$", t)
         or re.match(r"^(?:search|look)\s+(?:on\s+)?youtube\s+(?:for\s+)?(?P<q>.+)$", t)
         or re.match(r"^youtube\s+(?P<q>.+)$", t)
         or re.match(r"^(?:play|put on)\s+(?P<q>.+)$", t))
    if m:
        q = _subject(m.group("q"))
        if _meaningful(q) and not _url_for_site(q):
            return _youtube(q)

    # --- open a site or an app
    m = re.match(r"^(?:open|go to|goto|launch|start|pull up|take me to|navigate to|visit|bring up)\s+(?P<name>.+)$", t)
    if m:
        name = re.sub(r"^(?:the|my)\s+", "", m.group("name").strip())
        name = re.sub(r"\s+(?:website|site|app|application|program|page)$", "", name)
        url = _url_for_site(name)
        if url and (name not in _apps() or re.search(r"\b(site|website|page)\b|\.", m.group("name"))):
            return Action("site", url, name, f"Opening {name}")
        if name in _apps() or re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,30}", name):
            return Action("app", name, name, f"Opening {name}")
        return None

    # --- web search: "search for X", "google X", "look up X"
    m = re.match(r"^(?P<verb>search|google|look up|lookup|search up|find)\s+(?:me\s+)?(?:the web\s+|google\s+|online\s+)?(?:for\s+)?(?P<q>.+?)(?:\s+(?:online|on google|on the web))?$", t)
    if m and (m.group("verb") != "find" or not _QUESTION_LEAD.match(m.group("q"))):
        q = _subject(m.group("q"))
        if _meaningful(q) and len(q.split()) <= 14:
            return _search(q)
    return None


def _launch_app(name: str) -> tuple[bool, str]:
    known = _apps().get(name)
    if sys.platform == "win32":
        prog = known or (shutil.which(name) if re.fullmatch(r"[a-z0-9._-]+", name) else None)
        if not prog:
            return False, f"I don't know an app called {name}"
        try:
            subprocess.Popen(["cmd", "/c", "start", "", prog], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return True, f"Opening {name}"
        except OSError as exc:
            return False, f"couldn't open {name}: {exc}"
    if sys.platform == "darwin":
        if not known:
            return False, f"I don't know an app called {name}"
        res = subprocess.run(["open", "-a", known], capture_output=True)
        return (res.returncode == 0), (f"Opening {name}" if res.returncode == 0 else f"couldn't open {name}")
    prog = shutil.which(known or name) if re.fullmatch(r"[a-z0-9._-]+", known or name) else None
    if not prog:
        return False, f"I couldn't find {name} on this machine"
    try:
        subprocess.Popen([prog], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, f"Opening {name}"
    except OSError as exc:
        return False, f"couldn't open {name}: {exc}"


_VIDEO_ID = re.compile(r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})"')
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/124.0 Safari/537.36")


def _fetch_text(url: str, timeout: float = 6.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9",
                                               "Cookie": "CONSENT=YES+1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(3_000_000).decode("utf-8", "replace")


def first_video_url(query: str, fetch: Optional[Callable[[str], str]] = None) -> Optional[str]:
    """The watch URL of the first real video for a YouTube search, read from YouTube's own results page.

    Only a video id YouTube actually returned is ever used. Channels, playlists and Shorts are skipped.
    Returns None if YouTube can't be reached or its page has no video in it."""
    try:
        html = (fetch or _fetch_text)("https://www.youtube.com/results?search_query=" + quote_plus(query))
    except Exception:
        return None
    m = _VIDEO_ID.search(html or "")
    return ("https://www.youtube.com/watch?v=" + m.group(1)) if m else None


def run(action: Action, opener: Callable[[str], bool] = webbrowser.open,
        resolver: Optional[Callable[[str], Optional[str]]] = None,
        sender: Callable[[str], bool] = send_compose) -> tuple[bool, str]:
    """Do it. Returns (ok, sentence the cat can say)."""
    if action.kind == "need_address":
        return False, action.spoken
    if action.kind in ("email", "draft"):
        if not opener(action.target):
            return False, "I couldn't open your browser, so nothing was sent."
        if action.kind == "draft":
            return True, action.spoken
        if sender(parse_qs(urlsplit(action.target).query).get("su", [""])[0]):
            return True, f"I pressed send on the email to {action.label}. Check your Sent folder to be sure."
        return False, (f"{UNSENT}{action.label} is not sent: I couldn't confirm Gmail's compose window was "
                       "in front. Press Ctrl+Enter in that window to send it.")
    if action.kind == "snow":
        from . import snow
        return snow.start() if action.target == "on" else snow.stop()
    if action.kind == "app":
        ok, msg = _launch_app(action.target)
        if not ok and action.target in SITES:          # no desktop app, so open the website instead
            return run(Action("site", SITES[action.target], action.target, f"Opening {action.target}"), opener)
        return ok, msg
    if action.kind == "youtube":                       # go straight to the first video, not just the results
        video = (resolver or first_video_url)(action.label)
        if video:
            try:
                if opener(video):
                    return True, f"Playing {action.label} on YouTube"
            except Exception as exc:
                return False, f"couldn't open the browser: {type(exc).__name__}"
        spoken = f"I couldn't pick a video, so here are the YouTube results for {action.label}"
        try:
            ok = bool(opener(action.target))
        except Exception as exc:
            return False, f"couldn't open the browser: {type(exc).__name__}"
        return (True, spoken) if ok else (False, "I couldn't open your browser")
    try:
        ok = bool(opener(action.target))
    except Exception as exc:
        return False, f"couldn't open the browser: {type(exc).__name__}"
    return (True, action.spoken) if ok else (False, "I couldn't open your browser")
