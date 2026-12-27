"""Ask on WhatsApp and read the reply only while that prompt is open.

The question goes out through the same route the rest of Jarvis uses. A reply of
"allow 4f2a" (or just allow/deny while one prompt is open) lands in the server
store, and the poller picks it up here.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request

TOKEN_ENV = "SKYDIVE_ASK_TOKEN"
POLL_S = 2.0


def _base(cfg: dict) -> str:
    return str((cfg or {}).get("server_url") or "http://localhost:3000").rstrip("/")


def _token() -> str:
    return os.environ.get(TOKEN_ENV) or ""


def _call(url: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, method="POST" if payload is not None else "GET",
                                 headers={"content-type": "application/json", "x-jarvis-token": _token()})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return json.loads(resp.read() or b"{}")
    except (OSError, ValueError, urllib.error.URLError):
        return {}


def send(cfg: dict, prompt_id: str, question: str, reason: str) -> bool:
    """Put the question on WhatsApp. False when the server or token is missing."""
    if not _token():
        return False
    body = f"Jarvis needs an allow ({prompt_id}):\n{question}"
    if reason:
        body += f"\n({reason})"
    body += f"\n\nReply allow {prompt_id} or deny {prompt_id}."
    result = _call(_base(cfg) + "/api/skydive/ask", {"id": prompt_id, "text": body})
    return bool(result.get("ok"))


def watch(cfg: dict, prompt_id: str, settle, timeout: float = 60.0) -> None:
    """Poll until the store has an answer or the prompt times out."""
    if not _token():
        return
    deadline = time.monotonic() + timeout

    def run() -> None:
        while time.monotonic() < deadline:
            result = _call(f"{_base(cfg)}/api/skydive/ask/{prompt_id}")
            answer = result.get("answer")
            if answer in (True, False, "allow", "deny"):
                settle(answer is True or answer == "allow")
                return
            if result.get("closed"):
                return
            time.sleep(POLL_S)

    threading.Thread(target=run, daemon=True, name="jarvis-wa-watch").start()


def close(cfg: dict, prompt_id: str) -> None:
    """Answered somewhere else: stop reading WhatsApp for it."""
    if not _token():
        return
    threading.Thread(target=_call, args=(f"{_base(cfg)}/api/skydive/ask/{prompt_id}/close", {}),
                     daemon=True).start()
