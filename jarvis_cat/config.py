"""Settings. Defaults first, then ~/.jarvis-cat.json, then environment."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

CONFIG_PATH = Path.home() / ".jarvis-cat.json"
LOG_DIR = Path.home() / ".jarvis-cat"

DEFAULTS: dict = {
    "server_url": "http://localhost:3000",
    "spawn_server": True,
    "user": "",            # Jarvis profile key. Empty means owner.username from config.json
    "title": "Sir",
    "session_id": "jarvis-cat",
    "claps": {
        "sensitivity": 1.0,   # higher = easier to trigger
        "min_gap": 0.12,      # seconds between the two claps, lower bound
        "max_gap": 0.75,      # seconds between the two claps, upper bound
        "cooldown": 1.5,      # dead time after a successful double clap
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


def repo_root() -> Path:
    """Folder that holds server.js. JARVIS_HOME wins, else walk up from here."""
    env = os.environ.get("JARVIS_HOME")
    if env and (Path(env) / "server.js").exists():
        return Path(env)
    here = Path(__file__).resolve().parent
    for candidate in (here.parent, *here.parents):
        if (candidate / "server.js").exists():
            return candidate
    return here.parent


def _merge(base: dict, extra: dict) -> dict:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def _owner_from_repo() -> str:
    try:
        data = json.loads((repo_root() / "config.json").read_text(encoding="utf-8"))
        return str(data.get("owner", {}).get("username", "")).strip()
    except (OSError, ValueError):
        return ""


def load() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    try:
        _merge(cfg, json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    if os.environ.get("JARVIS_URL"):
        cfg["server_url"] = os.environ["JARVIS_URL"].rstrip("/")
    if os.environ.get("JARVIS_USER"):
        cfg["user"] = os.environ["JARVIS_USER"]
    if not cfg["user"]:
        cfg["user"] = _owner_from_repo()
    cfg["user"] = cfg["user"].strip().lower()
    cfg["server_url"] = cfg["server_url"].rstrip("/")
    return cfg


def save_look(look: str) -> None:
    """Remember cat or no cat for next launch, keeping every other setting."""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else {}
        data["look"] = look
        CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass              # a broken settings file is left alone
