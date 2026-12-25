"""Settings. Defaults first, then ~/.jarvis-cat.json, then environment."""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

CONFIG_PATH = Path.home() / ".jarvis-cat.json"
LOG_DIR = Path.home() / ".jarvis-cat"
DATA_DIR = Path(os.environ.get("JARVIS_DATA") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "JarvisApp")
LAST_GOOD = DATA_DIR / "last-good-url.json"
PROBE_TIMEOUT = 2.0

# The Render service this repo really runs on. jarvis.config.json names it too;
# this is the last resort when neither the .env nor the repo is beside the exe.
KNOWN_HOSTS = ("https://jarvis-6tig.onrender.com",)

DEFAULTS: dict = {
    "server_url": "http://localhost:3000",
    "spawn_server": True,
    "jarvis_home": "",       # folder holding server.js. Empty = find it (see repo_root)
    "user": "",            # Jarvis profile key. Empty means owner.username from config.json
    "title": "Sir",
    "session_id": "jarvis-cat",
    "url_fallbacks": [],   # tried in order when the configured address stops answering
    "notch": {             # the island the exe's notch uses
        "backend": "openpixel",            # "openpixel" = OpenPixel's island; "tk" = the built-in one
        "peek_note": "",
        "openpixel": {
            "path": "",                    # empty = look in LOCALAPPDATA\\JarvisApp\\openpixel, then PATH
            "port": 47823,                 # its loopback scripting port
        },
    },
    "claps": {
        "sensitivity": 1.0,   # higher = easier to trigger
        "min_gap": 0.16,      # seconds between the two claps, lower bound
        "max_gap": 0.45,      # seconds between the two claps, upper bound
        "cooldown": 1.5,      # dead time after a successful double clap
        "peak_match": 1.5,    # the two claps may differ in loudness by at most this factor
        "min_loud_blocks": 2, # a click is one block; a clap is at least two
    },
    "mic_device": None,       # sounddevice index or name; None = system default
    "look": "hidden",         # "hidden" = no cat, just Jarvis; "cat" = the desktop cat
    "wake_word": {"enabled": True, "threshold": 0.5},   # "hey jarvis"
    "hands": {                # screen control and teaching
        "provider": "inferway:qwen/qwen4-35b-a3b-uncensored",
        "fallback_provider": "gemini:gemini-3.1-flash-lite",
        "api_key": "",
        "dry_run": False,     # True = plan only, never touch the mouse
    },
    "tap_ms": 350,            # release before this = tap (teleport)
    "hold_ms": 1400,          # keep holding this long = shut down
    "proactive": {
        "enabled": True,
        "poll_seconds": 90,
        "wake": False,        # True lets a nudge summon the cat on its own
    },
    "watcher": {
        "enabled": False,          # off until you turn it on in ~/.jarvis-cat.json
        "fps": 10,                 # local captures per second, nothing is sent anywhere
        "settle_seconds": 1.0,     # screen must hold still this long before it counts as ready
        "change_threshold": 0.012, # mean pixel change (0 to 1) that counts as movement
        "cooldown_seconds": 20.0,  # minimum gap between two ready screens
        "debug": False,            # print a line each time a settled screen is captured
    },
    "widgets": {
        "restore": True,           # bring back your counters and timers (with their counts) next launch
        "hotkeys": True,           # global Ctrl+Alt+F1..F8 so you can count without leaving the game
    },
    "coach": {
        "mode": "fast",            # "fast": ~2 fps on Jarvis's sandbox PC. "classic": one look per interval_seconds
        "fps": 2,                  # fast mode: frames grabbed per second (0.5 to 4)
        "tip_gap_seconds": 6,      # fast mode: minimum seconds between spoken callouts (3 to 120)
        "interval_seconds": 30,    # classic mode: how often the coach looks at your screen (10 to 300)
        "speak": True,             # say callouts out loud; false keeps them on the COACH window only
    },
    "quips": True,
}

_RESOLVED_URL: str | None = None      # one resolution per process, so a probe never runs twice


def _server_dirs(cfg: dict | None = None) -> list:
    """Every folder worth looking in for server.js, in the order worth trying.

    A frozen exe has no repo around it, so the bundle and the data dir have to be on this
    list too; without them repo_root() was None, ensure_running() gave up, and the brain
    never started while the app still looked connected.
    """
    out: list = []
    for raw in (os.environ.get("JARVIS_HOME"), (cfg or {}).get("jarvis_home")):
        if raw:
            out.append(Path(str(raw)).expanduser())
    out.append(DATA_DIR)
    out.append(Path.home() / "Jarvis")
    here = Path(__file__).resolve().parent
    out += [here.parent, *here.parents]
    bundle = getattr(sys, "_MEIPASS", "")        # PyInstaller's temp extract dir
    if bundle:
        out += [Path(bundle), Path(bundle) / "seed"]
    out.append(Path.cwd())
    seen: list = []
    for path in out:
        try:
            path = path.resolve()
        except OSError:
            continue
        if path not in seen:
            seen.append(path)
    return seen


def repo_root(cfg: dict | None = None) -> Path | None:
    """Folder that holds server.js, or None. Never guesses: the folder has to have the file."""
    for candidate in _server_dirs(cfg):
        if (candidate / "server.js").exists():
            return candidate
    return None


def server_problem(cfg: dict | None = None) -> str:
    """Why a local server cannot be started, naming the folder that is short a file."""
    root = repo_root(cfg)
    if root is None:
        tried = ", ".join(str(p) for p in _server_dirs(cfg)[:4])
        return ("server.js isn't beside the app. Point jarvis_home (or JARVIS_HOME) at the "
                f"Jarvis folder; looked in {tried}")
    if not (root / "node_modules").exists():
        return f"{root} has server.js but no node_modules, run npm install there once"
    return ""


def code_dir() -> Path:
    """Folder this package was loaded from. Where seed() puts config.json."""
    return Path(__file__).resolve().parent.parent


def _dotenv(name: str) -> str:
    """First value for name in the machine's .env files. The process environment still wins upstream."""
    files = []
    root = repo_root()
    if root is not None:
        files.append(root / ".env")
    files.append(DATA_DIR / ".env")
    for path in files:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            if key.startswith("export "):
                key = key[7:].strip()
            if key != name:
                continue
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if value:
                return value
    return ""


def _merge(base: dict, extra: dict) -> dict:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def _config_files() -> list:
    """config.json where it can actually be: repo root, then the code dir, then the data dir."""
    files = []
    root = repo_root()
    if root is not None:
        files.append(root / "config.json")
    files += [code_dir() / "config.json", DATA_DIR / "config.json"]
    return [p for p in files if p.exists()]


def _owner_from_repo() -> str:
    for path in _config_files():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        name = str(data.get("owner", {}).get("username", "")).strip()
        if name:
            return name
    return ""


# ── the server address ────────────────────────────────────────────────────────

def _remote_url() -> str:
    """The deployment jarvis.config.json names (its remoteUrl). Empty when absent."""
    for folder in [repo_root(), code_dir(), DATA_DIR]:
        if folder is None:
            continue
        try:
            data = json.loads((folder / "jarvis.config.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        url = _clean(str(data.get("remoteUrl") or data.get("remote_url") or ""))
        if url:
            return url
    return ""


def _clean(url: str) -> str:
    return (url or "").strip().rstrip("/")


def last_good_url() -> str:
    """The address that answered last time. Empty when one never has."""
    try:
        data = json.loads(LAST_GOOD.read_text(encoding="utf-8"))
        return _clean(str(data.get("url", "")))
    except (OSError, ValueError):
        return ""


def remember_url(url: str) -> None:
    """Keep an address that just worked, so a dead one is not retried first next launch."""
    url = _clean(url)
    if not url:
        return
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        LAST_GOOD.write_text(json.dumps({"url": url}), encoding="utf-8")
    except OSError:
        pass


def probe_url(url: str, timeout: float = PROBE_TIMEOUT) -> bool:
    """Does this address answer its health check with a 200? Any failure is a no."""
    import urllib.request
    if not _clean(url):
        return False
    try:
        req = urllib.request.Request(_clean(url) + "/health", headers={"User-Agent": "jarvis"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return getattr(r, "status", 200) == 200
    except Exception:
        return False


def url_candidates(cfg: dict | None = None) -> list:
    """Every address worth trying: last-known good, the configured one, then the fallbacks."""
    cfg = cfg or {}
    out: list = []
    for url in [str(cfg.get("server_url") or ""), last_good_url()]:
        url = _clean(url)
        if url and url not in out:
            out.append(url)
    for url in (cfg.get("url_fallbacks") or []):
        url = _clean(str(url))
        if url and url not in out:
            out.append(url)
    # Hosts the repo .env already names. The baked address is often the wrong one (a
    # proxy, an old service); the real Jarvis is usually one of these.
    for key in ("JARVIS_PUBLIC_URL", "KEEP_ALIVE_URL", "STORE_BASE_URL"):
        url = _clean(os.environ.get(key) or _dotenv(key) or "")
        if url and url not in out:
            out.append(url)
    # jarvis.config.json's remoteUrl, then the compiled-in deployment host. The .env
    # above can still name an old service that answers /health without /api/chat.
    for url in (_remote_url(),) + tuple(KNOWN_HOSTS):
        url = _clean(url)
        if url and url not in out:
            out.append(url)
    if "http://localhost:3000" not in out:
        out.append("http://localhost:3000")
    return out


def probe_brain(url: str, timeout: float = 4.0) -> bool:
    """Does this address actually have /api/chat? A bad request is the cheap test:
    the route answers 400 Missing fields, a host without it answers 404. /health
    alone is not enough — the wrong host on the same account answers it too."""
    import urllib.error
    import urllib.request
    target = _clean(url)
    if not target:
        return False
    req = urllib.request.Request(target + "/api/chat", data=b"{}",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "jarvis"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return getattr(r, "status", 200) in (200, 400, 422)
    except urllib.error.HTTPError as exc:
        return exc.code in (400, 422)
    except Exception:
        return False


def resolve_url(cfg: dict | None = None) -> str:
    """First candidate whose /api/chat exists, else the first that answers /health.

    A host that answers its health check without the chat route is the failure this
    exists for: the exe sat on it and reported "no /api/chat" on every boot.
    """
    candidates = url_candidates(cfg)
    configured = _clean((cfg or {}).get("server_url") or "")
    for url in candidates:
        if probe_brain(url):
            if url != configured:
                print(f"  server  : {url} has /api/chat; using it")
            remember_url(url)
            return url
    # Render sleeps after a while idle; the request that wakes it can take half a
    # minute, well past the quick probe. Give a hosted address one slow try.
    for url in candidates:
        if "onrender.com" in url and probe_brain(url, timeout=25.0):
            if url != configured:
                print(f"  server  : {url} has /api/chat (woke it); using it")
            remember_url(url)
            return url
    for url in candidates:
        if probe_url(url):
            if url != configured:
                print(f"  server  : {url} answered a health check; using it")
            remember_url(url)
            return url
    if candidates:
        print(f"  server  : nothing answered a health check ({len(candidates)} tried)")
        return candidates[0]
    return ""


def load() -> dict:
    global _RESOLVED_URL
    cfg = copy.deepcopy(DEFAULTS)
    try:
        _merge(cfg, json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    if "JARVIS_URL" in os.environ:
        cfg["server_url"] = os.environ["JARVIS_URL"].strip().rstrip("/")   # empty is a real answer
    elif cfg["server_url"] == DEFAULTS["server_url"]:
        cfg["server_url"] = _dotenv("JARVIS_URL").strip().rstrip("/")     # only when nothing set one by hand
    if os.environ.get("JARVIS_USER"):
        cfg["user"] = os.environ["JARVIS_USER"]
    if not cfg["user"]:
        cfg["user"] = _owner_from_repo()
    cfg["user"] = cfg["user"].strip().lower()
    cfg["server_url"] = cfg["server_url"].rstrip("/")
    if _RESOLVED_URL is None:
        _RESOLVED_URL = resolve_url(cfg) if cfg["server_url"] or cfg.get("url_fallbacks") else ""
    if _RESOLVED_URL:
        cfg["server_url"] = _RESOLVED_URL
    cfg["url_candidates"] = url_candidates(cfg)
    return cfg


def save_look(look: str) -> None:
    """Remember cat or no cat for next launch, keeping every other setting."""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else {}
        data["look"] = look
        CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass              # a broken settings file is left alone
