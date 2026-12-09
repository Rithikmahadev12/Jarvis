"""Turn the real Snowy Desktop on and off for the cat.

The program itself is built by the "Snowy Desktop - Build exe" GitHub Action from snowy-desktop/ and
published as a release called snowy-latest. The first time the snow is turned on, this module downloads
that exe (checked against its SHA-256) into %LOCALAPPDATA%\\jarvis-cat\\snowy and starts it. Each later start
checks the published checksum and fetches a newer build by itself if you re-ran the workflow; offline, it
just starts the saved copy.

The repo defaults to Rithikmahadev12/Jarvis. Change it in ~/.jarvis-cat.json with
"snow": {"repo": "owner/name"}.

start() and stop() are called from the cat's action worker thread. They never touch Qt.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

DEFAULT_REPO = "Rithikmahadev12/Jarvis"
RELEASE_TAG = "snowy-latest"
EXE_NAME = "snowystarr.exe"
WINDOW_CLASS = "snowystarrApp"
WM_CLOSE = 0x0010
DOWNLOAD_TIMEOUT_S = 60
MIN_EXE_BYTES = 200_000
CONFIG_PATH = Path.home() / ".jarvis-cat.json"
_UA = "jarvis-cat-snow/1.0"

_lock = threading.Lock()
_downloading = False
_cancel = False
_last_error: Optional[str] = None
_proc: Optional[subprocess.Popen] = None


def attach(manager) -> None:
    """Kept so older callers still work. The snow no longer needs a manager."""


def detach() -> None:
    """Kept so older callers still work."""


def _windows() -> bool:
    return sys.platform == "win32"


def _window() -> int:
    if not _windows():
        return 0
    return int(ctypes.windll.user32.FindWindowW(WINDOW_CLASS, None) or 0)


def is_running() -> bool:
    return bool(_window())


def cache_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / "AppData" / "Local") / "jarvis-cat" / "snowy"


def exe_path() -> Path:
    return cache_dir() / EXE_NAME


def repo_name() -> str:
    try:
        configured = (json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("snow") or {}).get("repo")
    except (OSError, ValueError, AttributeError):
        configured = None
    return configured if isinstance(configured, str) and re.fullmatch(r"[\w.-]+/[\w.-]+", configured) else DEFAULT_REPO


def release_url(name: str, repo: Optional[str] = None) -> str:
    return f"https://github.com/{repo or repo_name()}/releases/download/{RELEASE_TAG}/{name}"


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_S) as response:
        return response.read()


def download(fetch=_fetch, target: Optional[Path] = None) -> Optional[str]:
    """Fetch snowystarr.exe into the cache. Returns None on success, or a short reason."""
    target = target or exe_path()
    try:
        expected = fetch(release_url(EXE_NAME + ".sha256")).decode("ascii", "replace").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            return "the published checksum looked wrong"
        data = fetch(release_url(EXE_NAME))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "the exe isn't published yet, run the Snowy Desktop - Build exe workflow on GitHub first"
        return f"GitHub answered {exc.code}"
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return f"couldn't reach GitHub ({type(exc).__name__})"
    if len(data) < MIN_EXE_BYTES or data[:2] != b"MZ":
        return "the download wasn't a Windows program"
    if hashlib.sha256(data).hexdigest() != expected:
        return "the download didn't match its checksum"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(".part")
        partial.write_bytes(data)
        os.replace(partial, target)
    except OSError as exc:
        return f"couldn't save the exe ({type(exc).__name__})"
    return None


def _file_hash(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def published_hash(fetch=_fetch) -> Optional[str]:
    try:
        value = fetch(release_url(EXE_NAME + ".sha256")).decode("ascii", "replace").strip().lower()
    except (urllib.error.URLError, OSError, TimeoutError):
        return None
    return value if re.fullmatch(r"[0-9a-f]{64}", value) else None


def _launch(exe: Path) -> tuple[bool, str]:
    global _proc
    if is_running():
        return True, "The snow is already falling"
    try:
        _proc = subprocess.Popen([str(exe)], cwd=str(exe.parent),
                                 creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    except OSError as exc:
        return False, f"couldn't start the snow: {type(exc).__name__}"
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if is_running():
            return True, "Let it snow"
        if _proc.poll() is not None:
            return False, f"the snow program closed straight away (code {_proc.returncode})"
        time.sleep(0.1)
    return True, "Let it snow"


def _download_then_launch(refresh: bool = False) -> None:
    global _downloading, _last_error
    try:
        error: Optional[str] = None
        if refresh:
            published = published_hash()
            if published and published != _file_hash(exe_path()):
                download()  # a failed refresh keeps the copy we have
        else:
            error = download()
        with _lock:
            _last_error = error
            cancelled = _cancel
        if error is None and not cancelled:
            _launch(exe_path())
    finally:
        with _lock:
            _downloading = False


def start() -> tuple[bool, str]:
    global _downloading, _cancel, _last_error
    if not _windows():
        return False, "Snowy Desktop only runs on Windows"
    if is_running():
        return True, "The snow is already falling"
    have_exe = exe_path().is_file()
    with _lock:
        if _downloading:
            return True, "Still getting the snow, it starts by itself when it's done"
        previous, _last_error = _last_error, None
        _downloading, _cancel = True, False
    threading.Thread(target=_download_then_launch, args=(have_exe,), daemon=True, name="snow-download").start()
    if have_exe:
        return True, "Let it snow"
    if previous:
        return True, f"Last try failed, {previous}. Trying again"
    return True, "Getting the snow for the first time, it starts by itself in a moment"


def stop() -> tuple[bool, str]:
    global _cancel, _proc
    if not _windows():
        return False, "Snowy Desktop only runs on Windows"
    hwnd = _window()
    if not hwnd:
        with _lock:
            if _downloading:
                _cancel = True
                return True, "Okay, the snow won't start when the download finishes"
        return True, "The snow wasn't on"
    ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline and _window():
        time.sleep(0.1)
    if _window() and _proc is not None and _proc.poll() is None:
        _proc.terminate()
    _proc = None
    return True, "Snow off"
