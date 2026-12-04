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
        "hide_from_capture": True, # your counters and the COACH window never show up in what the coach or a cue sees
    },
    "capture": {
        "window_hints": ["GeForce NOW"],  # window titles to follow, first match wins; else the window you are in
        "ceiling_fps": 60,         # the most it will ever try. It settles at what your PC can really hold
        "floor_fps": 5,
        "idle_fps": 12,            # only while the picture is completely still
        "cpu_budget_cores": 1.0,   # about how much CPU capture plus cue-matching may use
        "analysis_width": 1280,    # frames are shrunk to this width for matching and for the coach
        "hotkeys": True,           # Ctrl+Alt+L opens the teach screen without waiting on voice
    },
    "coach": {
        "heartbeat_seconds": 20,   # check-in while the action is live (8 to 300); skipped while the screen is still
        "min_gap_seconds": 6,      # never two looks closer than this
        "max_per_minute": 6,       # vision-quota guard. Your own questions get double this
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
