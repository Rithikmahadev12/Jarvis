"""The model the agent thinks with: Gemini tool calls, NVIDIA as the backup.

The rotation and the key are the same ones Skydive already uses. Function calls
are data here, not text, so the loop can act on them.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import urllib.request
from pathlib import Path

NVIDIA_URL = "https://integrate.api.nvidia.com/v1"
NVIDIA_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
MAX_TOKENS = 2048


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

    def available(self) -> str:
        """'' when a model can be reached, else the reason."""
        if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            return ""
        if os.environ.get("NVIDIA_API_KEY"):
            return ""
        return "no model key in .env (GEMINI_API_KEY or NVIDIA_API_KEY)"

    # --- one turn -------------------------------------------------------
    def ask(self, messages: list[dict], specs: list[dict]) -> tuple[str, list[dict], str]:
        """(text, tool calls, error). Text and calls can both be empty."""
        gemini_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        errors: list[str] = []
        if gemini_key and not self.name.startswith("nvidia:"):
            try:
                if _vendor() not in sys.path:
                    sys.path.insert(0, _vendor())
                from freefall.providers.gemini import tool_call  # noqa: PLC0415

                model = self.name.removeprefix("gemini:") or None
                text, calls, _used = asyncio.run(
                    tool_call(messages, specs, gemini_key, GEMINI_BASE, model, MAX_TOKENS))
                return text, calls, ""
            except Exception as exc:                       # noqa: BLE001
                errors.append(f"gemini: {type(exc).__name__}: {str(exc)[:120]}")
        nvidia = os.environ.get("NVIDIA_API_KEY")
        if nvidia:
            try:
                text, calls = self._nvidia(messages, specs, nvidia)
                return text, calls, ""
            except Exception as exc:                       # noqa: BLE001
                errors.append(f"nvidia: {type(exc).__name__}: {str(exc)[:120]}")
        return "", [], "; ".join(errors) or "no model key in .env"

    def _nvidia(self, messages: list[dict], specs: list[dict], key: str) -> tuple[str, list[dict]]:
        payload = {
            "model": os.environ.get("JARVIS_CLI_NVIDIA_MODEL") or NVIDIA_MODEL,
            "messages": [{"role": m.get("role") or "user", "content": m.get("content") or ""}
                         for m in messages],
            "tools": [{"type": "function", "function": s} for s in specs],
            "tool_choice": "auto",
            "temperature": 0.2,
            "max_tokens": MAX_TOKENS,
        }
        req = urllib.request.Request(
            f"{NVIDIA_URL}/chat/completions", data=json.dumps(payload).encode(), method="POST",
            headers={"authorization": f"Bearer {key}", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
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
