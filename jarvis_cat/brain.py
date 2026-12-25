"""Everything that talks to the Jarvis server. No Qt in here."""

from __future__ import annotations

import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

import requests

from . import config


# one 20 ms silent frame, enough for /api/transcribe to answer with a real status
_SILENT_WAV = (b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
               b"\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00data\x00\x00\x00" + b"\x00" * 32)


class ServerManager:
    """Make sure a Jarvis server is up. Only kills what it started itself."""

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.proc: Optional[subprocess.Popen] = None
        self.spawned = False

    @property
    def remote(self) -> bool:
        host = (urlparse(self.cfg["server_url"]).hostname or "").lower()
        return host not in ("localhost", "127.0.0.1", "::1", "0.0.0.0")

    def is_up(self) -> bool:
        for path in ("/health", "/api/status"):
            try:
                requests.get(self.cfg["server_url"] + path, timeout=12 if self.remote else 1.5)
                return True            # any HTTP answer means something is listening
            except requests.RequestException:
                continue
        return False

    def ensure_running(self, wait_s: int = 45) -> tuple[bool, str]:
        if self.remote:
            # Hosted server (Render). Never start a local one; a sleeping host just needs time.
            deadline = time.time() + 180
            while time.time() < deadline:
                if self.is_up():
                    return True, "connected to your hosted Jarvis"
                time.sleep(3)
            return False, "hosted Jarvis didn't wake up (Render free tier can take a minute, try again)"
        if self.is_up():
            return True, "attached to the running Jarvis server"
        if not self.cfg.get("spawn_server", True):
            return False, "Jarvis server is not running"
        node = shutil.which("node")
        if not node:
            return False, "Node.js isn't on PATH, so the server can't be started"
        root = config.repo_root(self.cfg)
        problem = config.server_problem(self.cfg)
        if root is None or problem:
            return False, problem

        port = self.cfg["server_url"].rsplit(":", 1)[-1].split("/")[0]
        env = dict(os.environ, PORT=port if port.isdigit() else "3000")
        env.setdefault("SANDBOX_PREWARM", "0")   # don't boot a cloud desktop on every cat launch
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = open(config.LOG_DIR / "server.log", "ab")
        kwargs: dict = {}
        if sys.platform == "win32":
            # CREATE_NO_WINDOW: the exe is a GUI process with no console, so node.exe
            # got a brand-new black terminal every time the server was started.
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | 0x08000000
        else:
            kwargs["start_new_session"] = True
        self.proc = subprocess.Popen([node, "server.js"], cwd=root, env=env,
                                     stdout=log, stderr=log, stdin=subprocess.DEVNULL, **kwargs)
        self.spawned = True
        deadline = time.time() + wait_s
        while time.time() < deadline:
            if self.proc.poll() is not None:
                return False, f"server crashed on startup (exit code {self.proc.returncode})"
            if self.is_up():
                return True, "started the Jarvis server"
            time.sleep(0.5)
        return False, "still starting"

    def alive(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    # The routes /api/chat and /api/transcribe are declared inline in server.js, not in
    # routes/, so nothing ever checked they existed. A server on an old branch answers
    # /health and 404s the chat, which used to look exactly like a healthy brain.
    def preflight(self, timeout: float = 20.0) -> tuple:
        """(chat_ok, stt_ok, why). Real requests, so a missing route names itself."""
        base = self.cfg["server_url"].rstrip("/")
        chat_ok, stt_ok, why = False, False, ""
        try:
            r = requests.post(base + "/api/chat", timeout=timeout, json={
                "message": "ping from the exe, answer in one word",
                "sessionId": "preflight", "userName": self.cfg.get("user") or "sir",
                "source": "cat"})
            if r.status_code == 404:
                why = "the server answered but has no /api/chat (old or wrong branch)"
            elif r.status_code >= 400:
                why = f"/api/chat said {r.status_code}"
            else:
                body = r.json() if r.content else {}
                if isinstance(body, dict) and str(body.get("reply") or "").strip():
                    chat_ok = True
                else:
                    why = "/api/chat answered without a reply field"
        except (requests.RequestException, ValueError) as exc:
            why = f"/api/chat unreachable ({type(exc).__name__})"
        try:
            r = requests.post(base + "/api/transcribe", timeout=timeout,
                              json={"audio": base64.b64encode(_SILENT_WAV).decode("ascii"),
                                    "mimeType": "audio/wav"})
            stt_ok = r.status_code < 400 and isinstance(r.json(), dict) and "text" in r.json()
            if not stt_ok and chat_ok:
                why = f"/api/transcribe said {r.status_code} (voice won't work, typing will)"
        except (requests.RequestException, ValueError):
            if chat_ok:
                why = "/api/transcribe unreachable (voice won't work, typing will)"
        return chat_ok, stt_ok, why

    def tail_log(self, lines: int = 12) -> str:
        try:
            text = (config.LOG_DIR / "server.log").read_text(encoding="utf-8", errors="replace")
            return "\n".join(text.strip().splitlines()[-lines:])
        except OSError:
            return ""

    def shutdown(self) -> None:
        if not (self.spawned and self.proc and self.proc.poll() is None):
            return
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                               capture_output=True, timeout=5)
            else:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


class JarvisClient:
    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.base = cfg["server_url"]
        self.http = requests.Session()

    def _tz(self) -> str:
        try:
            return time.tzname[0] if os.environ.get("TZ") is None else os.environ["TZ"]
        except Exception:
            return "UTC"

    def screen_text(self, png_b64: str) -> str:
        r = self.http.post(self.base + "/api/cat/screen", json={"image": png_b64}, timeout=120)
        r.raise_for_status()
        return str(r.json().get("text") or "").strip()

    def widget_spec(self, text: str) -> dict:
        """Ask the server to design an overlay widget. Returns raw spec data; the caller validates it."""
        r = self.http.post(self.base + "/api/cat/widget", json={"text": text}, timeout=30)
        r.raise_for_status()
        spec = r.json().get("spec")
        return spec if isinstance(spec, dict) else {}

    def coach_tip(self, png_b64: str, game: str = "", question: str = "", recent: Optional[list] = None,
                  trigger: str = "", activity: str = "") -> str:
        """One screen frame in, at most one short callout out. 'PASS' (or empty) means nothing to say.
        trigger says why this frame was sent; activity is calm, moderate or busy (how much the screen was moving)."""
        body = {"image": png_b64, "game": game, "question": question, "recent": list(recent or [])[-4:],
                "trigger": trigger, "activity": activity}
        r = self.http.post(self.base + "/api/cat/coach", json=body, timeout=60)
        r.raise_for_status()
        return str(r.json().get("tip") or "")

    # ----- fast coach: Jarvis's sandbox PC (Ollama), streamed to directly -----------------------------
    def coach_session(self) -> dict:
        """Ask the server to wake the sandbox's Ollama. {'ready': False} while booting, else {'ready': True, 'url', 'model'}."""
        r = self.http.post(self.base + "/api/cat/coach/session", json={}, timeout=30)
        if r.status_code >= 400:
            try:
                msg = r.json().get("error")
            except ValueError:
                msg = None
            raise RuntimeError(msg or f"server answered {r.status_code}")
        return r.json()

    def coach_keepalive(self) -> bool:
        """Heartbeat so the sandbox is not reaped as idle mid-match. False means it is gone and must be woken again."""
        r = self.http.post(self.base + "/api/cat/coach/keepalive", json={}, timeout=20)
        r.raise_for_status()
        return bool(r.json().get("alive"))

    @staticmethod
    def coach_direct(url: str, model: str, prompt: str, jpeg_b64: str, timeout: float = 25.0) -> str:
        """One small JPEG straight to the sandbox's Ollama. A fresh request (not self.http) so nothing meant for the
        Jarvis server rides along to another host. Short answers only, model kept resident."""
        body = {
            "model": model, "stream": False, "keep_alive": -1,
            "options": {"temperature": 0.2, "num_predict": 48, "num_ctx": 2048},
            "messages": [{"role": "user", "content": prompt, "images": [jpeg_b64]}],
        }
        r = requests.post(url.rstrip("/") + "/api/chat", json=body, timeout=timeout)
        r.raise_for_status()
        return str((r.json().get("message") or {}).get("content") or "")

    def sandbox_chat(self, prompt: str, timeout: float = 90.0) -> str:
        """One text-only question to the sandbox's unrestricted Ollama. Wakes the sandbox if it is asleep."""
        session = self.coach_session()
        if not session.get("ready"):
            raise RuntimeError("the sandbox is still waking up")
        url, model = str(session.get("url") or ""), str(session.get("model") or "")
        if not url or not model:
            raise RuntimeError("the server did not say which sandbox model to use")
        body = {"model": model, "stream": False, "keep_alive": -1,
                "options": {"temperature": 0.2, "num_predict": 900, "num_ctx": 8192},
                "messages": [{"role": "user", "content": prompt}]}
        r = requests.post(url.rstrip("/") + "/api/chat", json=body, timeout=timeout)
        r.raise_for_status()
        return str((r.json().get("message") or {}).get("content") or "").strip()

    def chat(self, message: str, screen: str = "") -> str:
        body = {
            "message": message,
            "sessionId": self.cfg["session_id"],
            "userName": self.cfg["user"] or "user",
            "userTitle": self.cfg["title"],
            "userTimezone": self._tz(),
            "source": "cat",
        }
        if screen:
            body["attachments"] = [{"name": "my-screen.txt", "textContent": screen}]
        r = self.http.post(self.base + "/api/chat", json=body, timeout=240)
        r.raise_for_status()
        data = r.json()
        text = str(data.get("reply") or data.get("message") or "").strip()
        self.last_route = (f"action={data.get('action')!s} intent={data.get('intent')!s} "
                           f"reply={'empty' if not text else str(len(text)) + ' chars'}")
        return text or "Done."

    def start_build(self, message: str, title: str) -> str:
        """Hand an approved idea to the server. It runs in the background there; returns the job id at once."""
        r = self.http.post(self.base + "/api/cat/build", json={
            "prompt": message, "title": title, "sessionId": self.cfg["session_id"],
            "userName": self.cfg["user"] or "user", "userTitle": self.cfg["title"]}, timeout=30)
        r.raise_for_status()
        job_id = str(r.json().get("jobId") or "")
        if not job_id:
            raise RuntimeError("server did not return a job id")
        return job_id

    def jobs(self) -> list:
        r = self.http.get(self.base + "/api/cat/jobs", timeout=20)
        r.raise_for_status()
        return list(r.json().get("jobs") or [])

    def transcribe(self, wav: bytes) -> str:
        body = {"audio": base64.b64encode(wav).decode(), "mimeType": "audio/wav"}
        r = self.http.post(self.base + "/api/transcribe", json=body, timeout=60)
        r.raise_for_status()
        return str(r.json().get("text") or "").strip()

    def reminders(self, user: str, tz: str = "") -> list:
        """What the account has coming up. Same /api/reminders the web client reads."""
        base = self.cfg["server_url"].rstrip("/")
        r = requests.get(base + "/api/reminders", timeout=20,
                         params={"user": user or "", "tz": tz or ""})
        r.raise_for_status()
        body = r.json() if r.content else {}
        items = body.get("items") if isinstance(body, dict) else None
        return items if isinstance(items, list) else []

    def nudge(self) -> Optional[str]:
        if not self.cfg["user"]:
            return None
        r = self.http.get(f"{self.base}/api/proactive/nudges/{self.cfg['user']}",
                          params={"tz": self._tz()}, timeout=20)
        r.raise_for_status()
        nudge = r.json().get("nudge")
        if isinstance(nudge, dict):
            return str(nudge.get("text") or "").strip() or None
        return str(nudge).strip() if nudge else None

    def pending(self) -> dict:
        r = self.http.get(self.base + "/api/approvals", timeout=10)
        r.raise_for_status()
        return r.json()

    def decide(self, approval_id: str, decision: str) -> tuple[bool, str]:
        r = self.http.post(f"{self.base}/api/approvals/{approval_id}/decide",
                           json={"decision": decision}, timeout=60)
        if r.ok:
            return True, ""
        try:
            return False, str(r.json().get("error") or r.text)
        except ValueError:
            return False, r.text

    def answer(self, approval_id: str, choice: str) -> tuple[bool, str]:
        r = self.http.post(f"{self.base}/api/approvals/{approval_id}/answer",
                           json={"choice": choice}, timeout=30)
        return r.ok, "" if r.ok else r.text


def parse_sse(lines) -> "iter":
    """Yield (event, data_dict) from an iterable of decoded SSE lines."""
    event, data = "message", []
    for line in lines:
        if line == "":
            if data:
                try:
                    yield event, json.loads("\n".join(data))
                except ValueError:
                    pass
            event, data = "message", []
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())


class ApprovalStream(threading.Thread):
    """Follows /api/approvals/stream and reconnects when it drops."""

    def __init__(self, base_url: str, on_event: Callable[[str, dict], None]) -> None:
        super().__init__(daemon=True)
        self.url = base_url + "/api/approvals/stream"
        self.on_event = on_event
        self._halt = threading.Event()

    def stop(self) -> None:
        self._halt.set()

    def run(self) -> None:
        backoff = 1.0
        while not self._halt.is_set():
            try:
                with requests.get(self.url, stream=True, timeout=(5, 90)) as r:
                    if r.status_code == 404:        # nus-server has no approvals
                        return
                    r.raise_for_status()
                    backoff = 1.0
                    for event, data in parse_sse(r.iter_lines(decode_unicode=True)):
                        if self._halt.is_set():
                            return
                        self.on_event(event, data)
            except requests.RequestException:
                pass
            self._halt.wait(backoff)
            backoff = min(backoff * 2, 20)
