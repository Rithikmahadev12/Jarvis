"""Google Gemini `streamGenerateContent` (SSE) over httpx."""

from __future__ import annotations

import asyncio
import re
import time

import httpx
from typing import AsyncIterator, Sequence

from ..redact import redact_provider_text
from ._http import sse_json
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec


def default_thinking(model: str) -> dict | None:
    """Lowest-latency thinking setting for a control loop.

    Gemini 2.x Flash takes `thinkingBudget: 0`; Gemini 3.x Flash (except 3.8)
    uses `thinkingLevel: minimal`; Gemini 4 models and `gemini-3.8-flash`
    reject `minimal` and support `low` as their lowest level. Gemini 2/3 Pro
    models keep defaults.
    """
    m = re.search(r"gemini-(\d+)(?:\.(\d+))?", model)
    major = int(m.group(1)) if m else 2
    minor = int(m.group(2)) if m and m.group(2) is not None else 0
    if major >= 4:
        if any(tag in model for tag in ("live", "image", "tts", "embedding", "decision")):
            return None
        return {"thinkingLevel": "low"}
    if "flash" not in model:
        return None
    if major < 3:
        return {"thinkingBudget": 0}
    if major == 3 and minor >= 8:
        return {"thinkingLevel": "low"}
    return {"thinkingLevel": "minimal"}


def build_payload(messages: list[Message], images: Sequence[Frame], max_tokens: int, thinking: dict | None) -> dict:
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    contents: list[dict] = []
    for m in messages:
        if m.role == "system":
            continue
        role = "model" if m.role == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m.content}]})
    if images:
        if not contents or contents[-1]["role"] != "user":
            contents.append({"role": "user", "parts": []})
        parts = [{"inline_data": {"mime_type": f.mime, "data": f.b64()}} for f in images]
        contents[-1]["parts"] = parts + contents[-1]["parts"]
    gen: dict = {"maxOutputTokens": max_tokens, "temperature": 0.2}
    if thinking:
        gen["thinkingConfig"] = dict(thinking)
    payload: dict = {"contents": contents, "generationConfig": gen}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    return payload


def _drop_thinking_for_retry(payload: dict, exc: ProviderError) -> bool:
    """Retry a bad request once, reusing the frames encoded for this turn."""
    # Only the prefix comes from the HTTP status. The error body or an SSE
    # error on a successful response can also mention "HTTP 400".
    if not str(exc).startswith("HTTP 400 from "):
        return False
    return payload["generationConfig"].pop("thinkingConfig", None) is not None


# Each model has its own free limit, so when one is full the next takes the same request.
# Fastest first; Gemma is last because it allows few tokens a minute.
POOL = (
    "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite",
    "gemini-3-flash-preview", "gemini-3.6-flash", "gemini-3.8-flash",
    "gemma-4-31b-it", "gemma-4-26b-a4b-it",
)
FIRST_WORD_S = 20.0                  # a model silent this long is passed over
MAX_WAIT = 65.0                      # a per-minute limit has cleared by then
_resting: dict[str, float] = {}      # model -> when it may be tried again
_strikes: dict[str, int] = {}        # model -> full replies in a row


def _rest_for(model: str, exc: ProviderError) -> float | None:
    """Seconds to leave a model alone after this error, or None when another model can't help."""
    text = str(exc)
    if text.startswith(("HTTP 401 ", "HTTP 403 ")) or "API key" in text:
        return None
    if text.startswith("HTTP 429 ") or "RESOURCE_EXHAUSTED" in text:
        _strikes[model] = _strikes.get(model, 0) + 1
        return 3600.0 if _strikes[model] >= 3 else 60.0      # three in a row: its day is used up
    if text.startswith(("HTTP 500 ", "HTTP 503 ")):
        return 30.0
    if text.startswith(("HTTP 400 ", "HTTP 404 ")):
        return 86400.0                                       # this key or request can't use it
    return None


class GeminiProvider:
    supports_images = True
    supports_audio_in = True  # via inline audio parts; the MVP streams text only
    # Gemini writes points on a 0-1000 grid whatever the prompt asks; the brain
    # converts them to the frame's pixels (commands.grid_to_frame).
    coordinate_space = "norm1000"

    def __init__(self, model: str, api_key: str | None, base_url: str, thinking: dict | None | str = "auto"):
        self.model = model.removeprefix("models/")
        self.name = f"gemini:{self.model}"
        self._key = api_key
        self.base_url = base_url
        # Flash models think by default; for a control loop latency matters more.
        self.thinking = default_thinking(self.model) if thinking == "auto" else thinking
        self.timing = StreamTiming()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self._key:
            raise ProviderError("no Gemini API key (set GEMINI_API_KEY)")
        if self.model not in POOL:
            async for text in self._one(self.model, self.thinking, messages, images, max_tokens):
                yield text
            return
        order = [self.model, *(m for m in POOL if m != self.model)]
        waited, last = 0.0, None
        while True:
            now = time.monotonic()
            model = next((m for m in order if _resting.get(m, 0) <= now), None)
            if model is None:                                # all full: wait for the first to free up
                pause = max(min(_resting[m] for m in order) - now, 0.1)
                if waited + pause > MAX_WAIT:
                    raise last or ProviderError("every Gemini model is at its limit, try again later")
                await asyncio.sleep(pause)
                waited += pause
                continue
            thinking = self.thinking if model == self.model else default_thinking(model)
            yielded = False
            try:
                reply = self._one(model, thinking, messages, images, max_tokens)
                try:
                    first = await asyncio.wait_for(anext(reply), FIRST_WORD_S)
                except StopAsyncIteration:
                    first = None
                if first is not None:
                    yielded = True
                    yield first
                    async for text in reply:
                        yield text
                _strikes.pop(model, None)
                return
            except (httpx.TransportError, TimeoutError) as exc:          # Google didn't answer in time: ask another
                if yielded:
                    raise
                last = exc
                _resting[model] = time.monotonic() + 30.0
                print(f"  skydive : {model} did not answer ({type(exc).__name__}), trying another")
            except ProviderError as exc:
                rest = None if yielded else _rest_for(model, exc)
                if rest is None:
                    raise
                last = exc
                _resting[model] = time.monotonic() + rest
                print(f"  skydive : {model} unavailable, trying another ({str(exc)[:60]})")

    async def _one(self, model, chosen, messages, images, max_tokens) -> AsyncIterator[str]:
        url = f"{self.base_url}/models/{model}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": self._key, "content-type": "application/json"}
        self.timing = StreamTiming()
        payload = build_payload(messages, images, max_tokens, chosen)
        retried = False
        while True:
            yielded = False
            try:
                async for ev in sse_json(
                    url, headers=headers, payload=payload, timing=self.timing, base_url=self.base_url
                ):
                    if "error" in ev:
                        err = ev["error"] if isinstance(ev["error"], dict) else {}
                        status = err.get("status", "unknown")
                        detail = redact_provider_text(str(err.get("message") or ""))[:200]
                        raise ProviderError(f"Gemini error: {status}" + (f": {detail}" if detail else ""))
                    for cand in ev.get("candidates", []):
                        for part in cand.get("content", {}).get("parts", []):
                            text = part.get("text")
                            if text and not part.get("thought"):
                                self.timing.mark_token()
                                # Any output rules out retrying the first request.
                                # Only a nonblank reply confirms the fallback.
                                if not yielded:
                                    yielded = not retried or not text.isspace()
                                yield text
                    usage = ev.get("usageMetadata")
                    if usage:
                        self.timing.input_tokens = usage.get("promptTokenCount")
                        self.timing.output_tokens = usage.get("candidatesTokenCount")
            except ProviderError as exc:
                if not yielded and _drop_thinking_for_retry(payload, exc):
                    retried = True
                    self.timing = StreamTiming()
                    continue
                raise
            if retried and yielded and model == self.model:
                self.thinking = None
            self.timing.mark_done()
            return


def create(model: str, config) -> GeminiProvider:
    return GeminiProvider(model, config.api_key("gemini"), config.base_url("gemini"))


# --- function calls, for the terminal agent ------------------------------
# The streaming path above yields text only; an agent needs a reply as data (a
# function name and its arguments), so this path does not stream and hands back
# parsed calls instead. It rotates models exactly like stream() does.

def _tool_payload(messages: list[dict], tools: list[dict], max_tokens: int, thinking: dict | None) -> dict:
    system = "\n\n".join(m.get("content") or "" for m in messages if m.get("role") == "system")
    contents: list[dict] = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        if role == "tool":
            contents.append({"role": "user", "parts": [{"functionResponse": {
                "name": m.get("name") or "tool", "response": {"result": m.get("content") or ""}}}]})
        elif role == "assistant":
            parts: list[dict] = []
            if m.get("content"):
                parts.append({"text": m["content"]})
            for call in m.get("calls") or []:
                parts.append({"functionCall": {"name": call.get("name"), "args": call.get("args") or {}}})
            if parts:
                contents.append({"role": "model", "parts": parts})
        else:
            contents.append({"role": "user", "parts": [{"text": m.get("content") or ""}]})
    gen: dict = {"maxOutputTokens": max_tokens, "temperature": 0.2}
    if thinking:
        gen["thinkingConfig"] = dict(thinking)
    payload: dict = {"contents": contents, "generationConfig": gen,
                     "tools": [{"functionDeclarations": tools}],
                     "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}}}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    return payload


def _parse_tool_reply(data: dict) -> tuple[str, list[dict]]:
    text, calls = [], []
    for cand in data.get("candidates", []):
        for part in (cand.get("content") or {}).get("parts", []):
            if part.get("text"):
                text.append(part["text"])
            fn = part.get("functionCall")
            if isinstance(fn, dict) and fn.get("name"):
                args = fn.get("args")
                calls.append({"name": str(fn["name"]), "args": args if isinstance(args, dict) else {}})
    return "".join(text).strip(), calls


async def tool_call(messages: list[dict], tools: list[dict], api_key: str, base_url: str,
                    model: str | None = None, max_tokens: int = 2048) -> tuple[str, list[dict], str]:
    """(text, calls, model that answered). Rotates models like stream() does."""
    if not api_key:
        raise ProviderError("no Gemini API key (set GEMINI_API_KEY)")
    order = [model or POOL[0], *(m for m in POOL if m != (model or POOL[0]))]
    waited, last = 0.0, None
    async with httpx.AsyncClient(timeout=120) as http:
        while True:
            now = time.monotonic()
            pick = next((m for m in order if _resting.get(m, 0) <= now), None)
            if pick is None:
                pause = max(min(_resting[m] for m in order) - now, 0.1)
                if waited + pause > MAX_WAIT:
                    raise last or ProviderError("every Gemini model is at its limit, try again later")
                await asyncio.sleep(pause)
                waited += pause
                continue
            payload = _tool_payload(messages, tools, max_tokens, default_thinking(pick))
            try:
                resp = await http.post(f"{base_url}/models/{pick}:generateContent",
                                       headers={"x-goog-api-key": api_key, "content-type": "application/json"},
                                       json=payload)
                if resp.status_code >= 400:
                    raise ProviderError(f"HTTP {resp.status_code} from {pick}: {redact_provider_text(resp.text)[:160]}")
                text, calls = _parse_tool_reply(resp.json())
                return text, calls, pick
            except httpx.TransportError as exc:              # google didn't answer: ask another
                last = exc
                _resting[pick] = time.monotonic() + 30.0
            except ProviderError as exc:
                rest = _rest_for(pick, exc)
                if rest is None:
                    raise
                last = exc
                _resting[pick] = time.monotonic() + rest
