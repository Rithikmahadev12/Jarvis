"""
jarvis_cat/openpixel.py — the bridge to OpenPixel's island.

OpenPixel already owns a notch: an island that drops out of the top of the
screen, with glass, spring physics and its own card language. While it runs it
also serves a loopback scripting API on 127.0.0.1:47823. So Jarvis does not need
a second island: this finds the exe, starts it if it is installed but closed,
and pushes states into that API.

The contract is the one in csharp/Services/LocalNetworkServers.cs
(HandleLoopbackRequest), not a guess:

  GET /notify?app=&title=&text=   a notification card; it also makes the island
                                  peek, which is what wake() and card() use
  GET /tile?id=&title=&value=&sub=  a live tile: a counter, a stat, a status
  GET /agent?name=&status=&step=&progress=&almost_done=&needs_input=
                                  a row on the agent tab for a long job
  GET /convert?path=            hand a file to its converter
  GET /status                   {"app":"OpenPixel","version":..,"loopback":true}

The API has no hide: nothing on the loopback can retract the island. Dismissal
is therefore Jarvis-local (the tray stops calling it up) and the island's own
auto-hide clears the pixels. That is honest in docs/OPENPIXEL-NOTCH.md.

Every call is best-effort and bounded: 1.2 s, no retries, no threads left
behind. No OpenPixel DLL and no Qt: just HTTP to localhost. If the exe is not
there, or its port stops answering, notch_host falls back to the shipped Tk
island.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_PORT = 47823
CREATE_NO_WINDOW = 0x08000000
TIMEOUT = 1.2            # seconds per call; the island is on this machine
LAUNCH_GRACE = 25.0      # a cold .NET start is slow; 8 s gave up on a working island
REACH_TTL = 1.0          # reachable() is cached this long, so visible() can call it
BUILD_GRACE = 240.0      # a first compile from source is slow; a cached one is not

SEARCH_NAMES = ("JarvisPixel.exe", "OpenPixel.exe", "openpixel.exe")


def _data_dir() -> Path:
    return Path(os.environ.get("JARVIS_DATA") or
                Path(os.environ.get("LOCALAPPDATA", Path.home())) / "JarvisApp")


class Bridge:
    """One OpenPixel install, on one port. Cheap to build, does nothing until used."""

    def __init__(self, port: int | None = DEFAULT_PORT, exe: str = "", root_dir: str = "") -> None:
        self.port = int(port or DEFAULT_PORT)
        self.exe = (exe or "").strip()
        self.root_dir = root_dir or ""
        self.last_error = ""
        self.started_by_us = False
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._reach_at = 0.0
        self._reach = False

    # --- where it lives ---------------------------------------------------
    def _candidates(self) -> list[Path]:
        out: list[Path] = []
        if self.exe:
            out.append(Path(self.exe))
        env = os.environ.get("OPENPIXEL_EXE")
        if env:
            out.append(Path(env))
        if getattr(sys, "frozen", False):
            # build.py puts the published folder next to the exe as openpixel/.
            out.append(Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "openpixel" / "JarvisPixel.exe")
        if self.root_dir:
            out += [Path(self.root_dir) / "openpixel" / name for name in SEARCH_NAMES]
            out.append(Path(self.root_dir) / "openpixel-out" / "JarvisPixel.exe")
        # a hand build from tools/openpixel/build.ps1 usually lands in one of these
        out.append(Path.cwd() / "openpixel-out" / "JarvisPixel.exe")
        out.append(Path.home() / "Jarvis" / "openpixel-out" / "JarvisPixel.exe")
        if getattr(sys, "frozen", False):
            here = Path(sys.executable).resolve().parent
            out += [here / "openpixel" / name for name in SEARCH_NAMES]
            out.append(here / "openpixel-out" / "JarvisPixel.exe")
        data = _data_dir() / "openpixel"
        out += [data / name for name in SEARCH_NAMES]
        out.append(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "JarvisPixel" / "JarvisPixel.exe")
        return [p for p in out if str(p)]

    def find_exe(self) -> str:
        """The installed executable, or an empty string. A configured path wins."""
        for path in self._candidates():
            try:
                if path.is_file():
                    return str(path)
            except OSError:
                continue
        for name in SEARCH_NAMES:
            found = shutil.which(name)
            if found:
                return found
        return ""

    def source_dir(self) -> str:
        """The vendored source a missing exe can be built from, or "". """
        roots = []
        if getattr(sys, "frozen", False):
            roots.append(Path(getattr(sys, "_MEIPASS", "")))
        if self.root_dir:
            roots.append(Path(self.root_dir))
        for root in roots:
            if not str(root):
                continue
            csproj = root / "third_party" / "openpixel" / "OpenPixel.csproj"
            if csproj.is_file():
                return str(csproj.parent)
        return ""

    def ensure_built(self) -> str:
        """The exe, compiling it once from the vendored source if it is missing.

        tools/openpixel/build.ps1 does the work, into %LOCALAPPDATA%\\JarvisApp\\openpixel.
        A stamp of the source version means this costs one compile ever, and a
        lost build (or an updated source) rebuilds instead of failing forever.
        """
        exe = self.find_exe()
        if exe:
            return exe
        src = self.source_dir()
        if not src or not sys.platform.startswith("win"):
            return ""
        script = Path(src).parent / ".." / "tools" / "openpixel" / "build.ps1"
        if not script.is_file() and self.root_dir:
            script = Path(self.root_dir) / "tools" / "openpixel" / "build.ps1"
        script = script.resolve()
        if not script.is_file():
            self.last_error = "no tools/openpixel/build.ps1 to build from"
            return ""
        try:
            version = (Path(src) / "version.txt").read_text(encoding="utf-8").strip()
        except OSError:
            version = "unknown"
        out_dir = _data_dir() / "openpixel"
        stamp = out_dir / "built.txt"
        try:
            if stamp.read_text(encoding="utf-8").strip() == version and self.find_exe():
                return self.find_exe()
        except OSError:
            pass
        with self._lock:
            try:                                  # another process may have just built it
                if stamp.read_text(encoding="utf-8").strip() == version and self.find_exe():
                    return self.find_exe()
            except OSError:
                pass
            print(f"  notch   : building OpenPixel {version} once from {src}")
            try:
                done = subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                     "-Source", src, "-OutputDir", str(out_dir)],
                    capture_output=True, text=True, timeout=BUILD_GRACE,
                    creationflags=CREATE_NO_WINDOW)
            except (OSError, subprocess.SubprocessError) as exc:
                self.last_error = f"build failed ({type(exc).__name__}: {exc})"
                print(f"  notch   : {self.last_error}")
                return ""
            if done.returncode != 0:
                tail = (done.stderr or done.stdout or "").strip().splitlines()[-3:]
                self.last_error = f"build failed: {' | '.join(tail) or 'exit %d' % done.returncode}"
                print(f"  notch   : {self.last_error}")
                return ""
        exe = self.find_exe()
        if exe:
            try:
                stamp.write_text(version, encoding="utf-8")
            except OSError:
                pass
        return exe

    # --- talking to it ----------------------------------------------------
    def _url(self, path: str, params: dict | None = None) -> str:
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        clean = {k: str(v) for k, v in (params or {}).items() if v not in (None, "")}
        if clean:
            url += "?" + urllib.parse.urlencode(clean, quote_via=urllib.parse.quote)
        return url

    def get(self, path: str, params: dict | None = None) -> dict | None:
        """One GET. None on any failure, with the reason kept in last_error."""
        try:
            with urllib.request.urlopen(self._url(path, params), timeout=TIMEOUT) as r:
                body = r.read(4096).decode("utf-8", "replace")
                status = r.status
            if status != 200:
                self.last_error = "HTTP %d" % status
                self._reach, self._reach_at = False, time.monotonic()
                return None
            self._reach, self._reach_at = True, time.monotonic()
            self.last_error = ""
            try:
                data = json.loads(body)
            except ValueError:
                return {"raw": body}
            return data if isinstance(data, dict) else {"raw": body}
        except Exception as exc:
            self.last_error = "%s: %s" % (type(exc).__name__, exc)
            self._reach, self._reach_at = False, time.monotonic()
            return None

    def status(self) -> dict | None:
        return self.get("/status")

    def reachable(self) -> bool:
        """Is the island up right now? Cached for REACH_TTL so this can be called often."""
        with self._lock:
            if time.monotonic() - self._reach_at < REACH_TTL:
                return self._reach
        data = self.status()
        return bool(data and data.get("loopback") is True)

    def available(self) -> bool:
        """Either it is already up, or there is an exe to start. The backend test."""
        return bool(self.find_exe()) or self.reachable()

    def ensure_running(self) -> bool:
        """Up and answering. Starts the exe detached if it is installed but closed."""
        if self.reachable():
            return True
        exe = self.find_exe() or self.ensure_built()
        if not exe:
            self.last_error = self.last_error or "JarvisPixel.exe not found (build it with tools/openpixel/build.ps1)"
            return False
        try:
            flags = CREATE_NO_WINDOW if sys.platform.startswith("win") else 0
            # --no-install: without it the island takes itself for a lone installer exe
            # (it looks for OpenPixel.dll, ours is JarvisPixel.dll), copies only the exe
            # to Programs\\OpenPixel and quits, so its port never opens.
            self._proc = subprocess.Popen([exe, "--no-install"], close_fds=True, creationflags=flags,
                                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL)
            self.started_by_us = True
        except OSError as exc:
            self.last_error = "could not start %s (%s: %s)" % (exe, type(exc).__name__, exc)
            return False
        deadline = time.monotonic() + LAUNCH_GRACE
        while time.monotonic() < deadline:
            time.sleep(0.25)
            if self.reachable():
                return True
        code = self._proc.poll()
        ended = "" if code is None else " (it exited with code %s)" % code
        self.last_error = "%s started, but port %d never opened%s" % (exe, self.port, ended)
        return False

    def shutdown(self) -> None:
        """Close what Jarvis started. An OpenPixel the user already had keeps running."""
        proc, self._proc = self._proc, None
        if proc is None or not self.started_by_us:
            return
        self.started_by_us = False
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            pass

    def dismiss(self) -> bool:
        """Jarvis-local hide: the loopback API has none, so this closes the
        instance Jarvis started. An OpenPixel the user already had running is
        left alone and falls back to its own auto-hide, which clears the pixels."""
        self.shutdown()
        return True

    # --- the verbs --------------------------------------------------------
    def notify(self, title: str, text: str = "", app: str = "Jarvis") -> bool:
        return self.get("/notify", {"app": app, "title": title, "text": text}) is not None

    def wake(self, note: str = "") -> bool:
        """Bring the island up: a notification makes it peek."""
        return self.notify("Jarvis", note or "Ready")

    def open(self) -> bool:
        """Open the island properly, with a card in it."""
        return self.notify("Jarvis", "Listening")

    def card(self, title: str, text: str = "") -> bool:
        return self.notify(title or "Jarvis", text)

    def tile(self, tid: str, title: str, value, sub: str = "") -> bool:
        return self.get("/tile", {"id": tid, "title": title, "value": value, "sub": sub}) is not None

    def agent(self, name: str, status: str, step: str = "", percent: int | None = None) -> bool:
        """A long job on its agent row. Progress also drives its almost-done state."""
        params = {"name": name, "status": status, "step": step}
        if percent is not None:
            params["progress"] = max(0, min(100, int(percent)))
        if (status or "").lower() == "needs input":
            params["needs_input"] = "1"
        return self.get("/agent", params) is not None
