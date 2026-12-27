"""The model the agent thinks with.

Inferway first: OpenAI-compatible, function calls, no per-second cap. NVIDIA
second. Gemini last, and kept mostly for the one thing only it can do here —
read a screenshot — instead of spending its 15-requests-a-minute ceiling on
every tool call.

.env:
  INFERWAY_API_KEY     the brain (free daily quota, no per-second cap)
  NVIDIA_API_KEY       backup
  GEMINI_API_KEY       eyes
  GEMINI_API_KEY2..9   more eyes; the numbered copies are tried in order when
                       one is rejected, since a spent or revoked key is the
                       common failure and there is usually another behind it

Nothing here retries a turn; the agent loop is the retry. A key that answers
401/403 is latched off by value for the life of the process, and only when
every key of a tier is rejected is the tier itself skipped.
"""

from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

INFERWAY_URL = "https://api.inferway.ai/v1"
INFERWAY_MODEL = "qwen/qwen4-35b-a3b-uncensored"
NVIDIA_URL = "https://integrate.api.nvidia.com/v1"
NVIDIA_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
VISION_MODEL = "gemini-3.5-flash-lite"
MAX_TOKENS = 2048
MAX_IMAGES = 3
MAX_IMAGE_BYTES = 6 * 1024 * 1024

KEY_ENVS = {
    "inferway": ["INFERWAY_API_KEY"],
    "nvidia": ["NVIDIA_API_KEY"],
    "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
}
KEY_SLOTS = ("", "2", "3", "4", "5", "6", "7", "8", "9")


class ModelError(Exception):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


def _vendor() -> str:
    return str(Path(__file__).resolve().parents[1] / "vendor")


def load_env() -> None:
    root = Path(__file__).resolve().parents[2] / ".env"
    home = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "JarvisApp" / ".env"
    for path in (root, home):
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            continue
        for line in lines:
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#") and value.strip():
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class Model:
    def __init__(self, name: str | None = None) -> None:
        load_env()
        self.name = (name or "").strip()
        self.dead: dict[str, str] = {}
        self.dead_keys: set[str] = set()

    # --- what is reachable ---------------------------------------------
    def _keys(self, tier: str) -> list[str]:
        """Every key configured for a tier, base name first, then the numbered
        copies. Deduped, so an alias pointing at the same key is used once."""
        found: list[str] = []
        for env in KEY_ENVS.get(tier, []):
            for slot in KEY_SLOTS:
                value = os.environ.get(env + slot, "").strip().strip("\"'")
                if value and value not in found:
                    found.append(value)
        return found

    def _key(self, tier: str) -> str:
        """The first key for a tier that has not been rejected yet."""
        for value in self._keys(tier):
            if value not in self.dead_keys:
                return value
        return ""

    def available(self) -> str:
        """'' when some model can be reached, else the reason."""
        for tier in ("inferway", "nvidia", "gemini"):
            if self._key(tier) and tier not in self.dead:
                return ""
        if any(self._keys(t) for t in ("inferway", "nvidia", "gemini")):
            return "; ".join(f"{t}: {r}" for t, r in self.dead.items())
        return "no model key in .env (INFERWAY_API_KEY)"

    def vision(self) -> bool:
        """True when a model here can read a picture (screenshots)."""
        return bool(self._key("gemini")) and "gemini" not in self.dead

    def _spend(self, tier: str, key: str, exc: ModelError) -> None:
        """A rejected key is burnt; the tier only dies with its last key."""
        if exc.status not in (401, 403):
            return
        self.dead_keys.add(key)
        if not self._key(tier):
            self.dead[tier] = str(exc)[:120]

    # --- one turn -------------------------------------------------------
    def ask(self, messages: list[dict], specs: list[dict]) -> tuple[str, list[dict], str]:
        """(text, tool calls, error). Both can be empty."""
        wanted = self.name.partition(":")[0]
        order = ["inferway", "nvidia", "gemini"]
        if wanted in order:
            order = [wanted] + [t for t in order if t != wanted]
        errors: list[str] = []
        for tier in order:
            for key in [k for k in self._keys(tier) if k not in self.dead_keys]:
                if tier in self.dead:
                    break
                try:
                    if tier == "gemini":
                        return (*self._gemini(messages, specs, key), "")
                    return (*self._openai(
                        tier,
                        os.environ.get("INFERWAY_BASE_URL") or INFERWAY_URL if tier == "inferway" else NVIDIA_URL,
                        key,
                        os.environ.get("INFERWAY_MODEL") or INFERWAY_MODEL if tier == "inferway"
                        else os.environ.get("JARVIS_CLI_NVIDIA_MODEL") or NVIDIA_MODEL,
                        messages, specs), "")
                except ModelError as exc:
                    self._spend(tier, key, exc)
                    errors.append(f"{tier}: {str(exc)[:120]}")
                    if exc.status not in (401, 403):
                        break      # a 429/400 says nothing about the next key
        return "", [], "; ".join(errors) or "no model key in .env (INFERWAY_API_KEY)"

    def _openai(self, tier: str, url: str, key: str, model: str,
                messages: list[dict], specs: list[dict]) -> tuple[str, list[dict]]:
        payload = {
            "model": model,
            "messages": [{"role": m.get("role") or "user", "content": m.get("content") or ""}
                         for m in messages],
            "tools": [{"type": "function", "function": s} for s in specs],
            "tool_choice": "auto",
            "temperature": 0.2,
            "max_tokens": MAX_TOKENS,
        }
        try:
            data = self._post(url.rstrip("/") + "/chat/completions", key, payload)
        except ModelError as exc:
            # A model that will not take the tool schema (or that caps tokens
            # lower) is worth one plain answer rather than a dead turn.
            if exc.status != 400:
                raise
            payload.pop("tools", None)
            payload.pop("tool_choice", None)
            payload["max_tokens"] = 1024
            data = self._post(url.rstrip("/") + "/chat/completions", key, payload)
        message = ((data.get("choices") or [{}])[0].get("message") or {})
        calls = []
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            if fn.get("name"):
                calls.append({"name": fn["name"], "args": args if isinstance(args, dict) else {}})
        return (message.get("content") or "").strip(), calls

    def _gemini(self, messages: list[dict], specs: list[dict], key: str) -> tuple[str, list[dict]]:
        if _vendor() not in sys.path:
            sys.path.insert(0, _vendor())
        from freefall.providers.gemini import tool_call  # noqa: PLC0415

        model = self.name.partition(":")[2] or None
        try:
            text, calls, _used = asyncio.run(
                tool_call(messages, specs, key, GEMINI_BASE, model, MAX_TOKENS))
        except Exception as exc:                                  # noqa: BLE001
            status = 401 if "401" in str(exc) else 403 if "403" in str(exc) else 0
            raise ModelError(f"{type(exc).__name__}: {str(exc)}", status) from None
        return text, calls

    # --- eyes ------------------------------------------------------------
    def describe(self, paths: list[str]) -> str:
        """Read screenshots with the vision model. '' when it cannot."""
        if "gemini" in self.dead or not paths:
            return ""
        parts: list[dict] = []
        for raw in paths[:MAX_IMAGES]:
            path = Path(raw)
            try:
                if not path.is_file() or path.stat().st_size > MAX_IMAGE_BYTES:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            mime = mimetypes.guess_type(path.name)[0] or "image/png"
            parts.append({"inline_data": {"mime_type": mime,
                                          "data": base64.b64encode(data).decode("ascii")}})
        if not parts:
            return ""
        parts.append({"text": "These are screenshots of the user's screen. Say what is on "
                              "them in under 120 words: which app or window is in front, any "
                              "error or dialog text, and what changed."})
        payload = {"contents": [{"role": "user", "parts": parts}],
                   "generationConfig": {"temperature": 0.1, "maxOutputTokens": 400}}
        model = os.environ.get("JARVIS_VISION_MODEL") or VISION_MODEL
        url = f"{GEMINI_BASE}/models/{model}:generateContent"
        for key in [k for k in self._keys("gemini") if k not in self.dead_keys]:
            try:
                data = self._post(url, key, payload, header="x-goog-api-key")
            except ModelError as exc:
                self._spend("gemini", key, exc)
                continue
            chunks = []
            for cand in data.get("candidates") or []:
                for part in ((cand.get("content") or {}).get("parts") or []):
                    if part.get("text"):
                        chunks.append(part["text"])
            return " ".join(chunks).strip()
        return ""

    # --- transport -------------------------------------------------------
    def _post(self, url: str, key: str, payload: dict, header: str = "authorization") -> dict:
        head = {header: key if header != "authorization" else f"Bearer {key}",
                "content-type": "application/json"}
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers=head)
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:200]
            raise ModelError(f"HTTP {exc.code}: {body}", exc.code) from None
        except (urllib.error.URLError, TimeoutError) as exc:
            raise ModelError(str(exc)) from None
