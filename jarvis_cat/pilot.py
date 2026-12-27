"""Jarvis's hands and teacher: runs the vendored Freefall engine (MIT, see vendor/FREEFALL_LICENSE)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

VENDOR = str(Path(__file__).resolve().parent / "vendor")
KEY_NAMES = {"gemini": "GEMINI_API_KEY", "gemini-live": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY",
             "anthropic": "ANTHROPIC_API_KEY",
             "openrouter": "OPENROUTER_API_KEY", "deepseek": "DEEPSEEK_API_KEY",
             "inferway": "INFERWAY_API_KEY"}
DEFAULT_PROVIDER = "inferway:qwen/qwen4-35b-a3b-uncensored"
DEFAULT_FALLBACK = "gemini:gemini-3.1-flash-lite"
# Streaming brain. Opt-in: DEFAULT_PROVIDER above stays the screenshot-per-step one.
DEFAULT_LIVE_MODEL = "gemini-4-live"
# When the streaming brain is primary, Gemini flash-lite is the wrong fallback -
# one 429 would take the primary and the way out in the same breath.
LIVE_FALLBACK = "inferway:qwen/qwen4-35b-a3b-uncensored"
LIVE_LAST_RESORT = "ollama:qwen4-35b-a3b"
FALLBACK = "\x00fallback:"
REFUSED = "\x00refused:"


NVIDIA_URL = "https://integrate.api.nvidia.com/v1"
NVIDIA_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
GEMINI_FAST = "gemini:gemini-3.5-flash-lite"


def pick_hands(cfg: dict) -> dict:
    """Gemini first (it rotates its own models), then Gemini Live, then NVIDIA when there is a key for it."""
    load_env()
    # the quick safety check stays on Lite, so it does not eat the smart model's small allowance
    cfg = {"decider": f"structured:{GEMINI_FAST}", **cfg, "provider": GEMINI_FAST, "fallback_provider": f"gemini-live:{DEFAULT_LIVE_MODEL}"}
    cfg.pop("last_resort_provider", None)
    key = os.environ.get("NVIDIA_API_KEY")
    if key:
        os.environ["OPENAI_COMPATIBLE_API_KEY"] = key
        os.environ["FREEFALL_OPENAI_COMPATIBLE_BASE_URL"] = NVIDIA_URL
        cfg["last_resort_provider"] = f"openai-compatible:{NVIDIA_MODEL}"
    return cfg


def _resolve(spec: str, cfg: dict) -> str:
    """Expand the bare `gemini-live` alias into `gemini-live:<live_model>`."""
    if spec.strip() == "gemini-live":
        return f"gemini-live:{str((cfg or {}).get('live_model') or DEFAULT_LIVE_MODEL)}"
    return spec


def provider_specs(cfg: dict) -> list:
    """Specs to try, in order. A streaming primary gets a different-vendor
    fallback and the local box behind it; anything else keeps the old pair."""
    cfg = cfg or {}
    primary = _resolve(str(cfg.get("provider") or DEFAULT_PROVIDER), cfg)
    if primary.startswith("gemini-live:"):
        chain = [primary, str(cfg.get("fallback_provider") or LIVE_FALLBACK)]
        chain.append(str(cfg.get("last_resort_provider") or LIVE_LAST_RESORT))
        seen: list = []
        for spec in chain:
            if spec and spec not in seen:
                seen.append(spec)
        return seen
    fallback = str(cfg.get("fallback_provider") or DEFAULT_FALLBACK)
    chain = [primary] if not fallback or fallback == primary else [primary, fallback]
    last = str(cfg.get("last_resort_provider") or "")
    return chain + [last] if last and last not in chain else chain

_LEAD = r"^(?:(?:hey |ok |okay )?jarvis[, ]+)?(?:(?:please|can you|could you) )?"
_GUIDE = re.compile(_LEAD + r"(?:teach me|show me (?:how|where)|guide me|walk me through|how do i|where (?:is|do i)|"
                    r"point (?:at|to)|circle|highlight)\b", re.I)
_ACT = re.compile(_LEAD + r"(?:(?:double |right )?click|drag|scroll (?:in|on|through|to)|take over|"
                  r"use my (?:pc|computer)|on my (?:pc|computer|screen)\b|do (?:this|it) (?:on|for) |"
                  r"open .+? (?:and|then) (?:find|click|search|send|go|type|play|turn|change))", re.I)
_STOP = re.compile(_LEAD + r"(?:stop|cancel|abort)(?: (?:that|it|clicking|everything))?[.!]?$", re.I)


_REFUSAL = re.compile(r"safety|blocked|prohibited|refus|policy|recitation", re.I)
# The model doing the work said no (or could not) without touching anything: "I can't do that", "I'm unable", "as an AI".
_NO = re.compile(r"\b(?:i\s*(?:can't|cannot|can not|won't|will not|am unable|'m unable|am not able|'m not able|"
                 r"didn't|couldn't|don't have (?:access|permission))|"
                 r"unable to|not able to|as an ai\b|(?:i )?(?:do not|don't) have the ability|"
                 r"not (?:allowed|permitted)|can'?t (?:do|help|assist|see|access|reach))", re.I)


def refused(summary: str, commands: int) -> bool:
    """True when the hands model answered but did nothing and its words sound like a no.
    The controller then asks the unrestricted sandbox chat instead of speaking the no."""
    return commands == 0 and bool(_NO.search(summary or ""))


def load_env(paths=None) -> None:
    """Read KEY=value lines from .env files. Real environment variables win.

    The repo-root .env comes first and is the only place a key belongs. The
    per-user copies are read only when the root is absent (a frozen exe started
    from a Start-menu shortcut has no repo to look at), so a dev run and a
    packaged run cannot drift apart while the root exists.
    """
    if paths is None:
        root = Path(__file__).resolve().parents[1] / ".env"
        home = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        paths = [root] if root.exists() else [home / "JarvisApp" / ".env", Path.home() / ".jarvis-cat" / ".env"]
    for path in paths:
        try:
            lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError):
            continue
        for line in lines:
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#"):
                value = value.strip().strip("\"'")
                if value:
                    os.environ.setdefault(key.strip(), value)


def can_fall_back(error: str, commands: int, stopped: bool) -> bool:
    """Back up a broken run only: nothing done yet, not stopped by you, and not the model saying no."""
    # NVIDIA's outage message has "safety" in it, but it is a dead server and not the model saying no
    error = (error or "").replace("content safety screening is temporarily unavailable", "unavailable")
    return not stopped and commands == 0 and not _REFUSAL.search(error)


def parse(text: str) -> Optional[str]:
    """'guide' (show, never touch), 'act' (use mouse and keyboard), 'stop', or None."""
    t = (text or "").strip()
    for kind, rx in (("stop", _STOP), ("guide", _GUIDE), ("act", _ACT)):
        if rx.match(t):
            return kind
    return None


class Sink:
    """Sits between the planner and the executor: drawings and speech go to the UI, the rest is input."""

    def __init__(self, inner, on_draw, on_say) -> None:
        self.inner, self.on_draw, self.on_say = inner, on_draw, on_say

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def __setattr__(self, name, value):
        if name in ("inner", "on_draw", "on_say"):
            object.__setattr__(self, name, value)
        else:
            setattr(self.inner, name, value)

    async def execute(self, cmd, frame):
        if cmd.verb in ("say", "answer"):
            self.on_say(cmd.args.get("text", ""))
        if frame is not None and (cmd.verb in ("point_at", "box", "highlight", "ellipse", "circle", "line", "arrow",
                                               "label", "card", "text", "step", "stroke", "pen", "marker",
                                               "answer", "clear", "erase")):
            self.on_draw((cmd.verb, dict(cmd.args), frame.width, frame.height))
        return await self.inner.execute(cmd, frame)


# One Allow covers these for the rest of the task: they come from the screen being hard to read, not
# from the step doing harm. Sending, deleting, paying, closing and risky-looking targets always ask.
ROUTINE_REASONS = ("the focused element is", "multiline text presses Return", "no usable risk score")


def is_routine(task: str, reason: str) -> bool:
    if VENDOR not in sys.path:
        sys.path.insert(0, VENDOR)
    from freefall.decide.local import risky
    # a message can't be taken back: never cover Return in those tasks with an earlier Allow
    messaging = re.search(r"\b(text|message|msg|dm|send|reply|email|mail|post|chat|tell)\b", task, re.I)
    return (reason.startswith(ROUTINE_REASONS) and "Return may send" not in reason
            and not messaging and not risky(task))


class Pilot(QObject):
    say = Signal(str)
    draw = Signal(object)
    confirm = Signal(str, object)       # (question, concurrent Future that wants True/False)
    finished = Signal(str)
    fallback = Signal(str, str)         # (task, why): hand it to Jarvis's normal chat brain
    refused = Signal(str, str)          # (task, words): the hands model said no, ask the sandbox chat

    def __init__(self, cfg: dict) -> None:
        super().__init__()
        self.cfg = cfg.get("hands") or {}
        self.busy = False
        self._killswitch = None
        self._asking = False
        self._task, self._approved = "", False

    def problem(self) -> str:
        """Why it cannot run, or '' when it can."""
        load_env()
        if sys.version_info < (3, 11):
            return "Screen control needs Python 3.11 or newer."
        primary = str(self.cfg.get("provider") or DEFAULT_PROVIDER)
        missing = []
        for spec in provider_specs(self.cfg):
            vendor = spec.split(":")[0]
            name = KEY_NAMES.get(vendor)
            if name and self.cfg.get("api_key") and spec.startswith(primary.split(":")[0] + ":"):
                os.environ[name] = self.cfg["api_key"]
            if not name or os.environ.get(name) or vendor == "ollama":
                continue
            missing.append(name)
        if missing:
            return f"I need an API key. Put {missing[0]} in your Jarvis .env file."
        return ""

    def start(self, task: str, guide: bool) -> None:
        self.busy = True
        threading.Thread(target=self._thread, args=(task, guide), daemon=True).start()

    def stop(self) -> None:
        if self._killswitch:
            self._killswitch.trigger("user said stop")

    def _thread(self, task: str, guide: bool) -> None:
        specs = provider_specs(self.cfg)
        self._task, self._approved = task, False      # an Allow never carries to the next task
        summary = ""
        for i, spec in enumerate(specs):
            try:
                summary = asyncio.run(self._run(task, guide, spec))
            except Exception as exc:
                summary = f"That failed: {type(exc).__name__}: {exc}"
                if not (self._killswitch and self._killswitch.stopped):
                    summary = FALLBACK + summary
            stopped = bool(self._killswitch and self._killswitch.stopped)
            if not (summary.startswith(FALLBACK) and can_fall_back(summary, 0, stopped) and i + 1 < len(specs)):
                break
            self._killswitch, self.busy = None, False
            print(f"  hands   : {spec} did nothing - retrying with {specs[i + 1]}")
        self._killswitch, self.busy = None, False
        if summary.startswith(REFUSED):
            self.refused.emit(task, summary[len(REFUSED):])
        elif summary.startswith(FALLBACK):
            self.fallback.emit(task, summary[len(FALLBACK):])
        else:
            self.finished.emit(summary)

    async def _ask(self, cmd, verdict) -> bool:
        routine = is_routine(self._task, verdict.reason)
        if routine and self._approved:
            print(f"  hands   : already allowed for this task: {cmd.verb} ({verdict.reason[:60]})")
            return True
        note = "\nAllow covers small steps like this for the whole task." if routine else ""
        answer: concurrent.futures.Future = concurrent.futures.Future()
        self._asking = True
        try:
            self.confirm.emit(f"{cmd.raw}\n({verdict.reason}){note}", answer)
            ok = await asyncio.wait_for(asyncio.wrap_future(answer), 60)
            self._approved = self._approved or bool(ok)
            return ok
        except asyncio.TimeoutError:
            return False
        finally:
            await asyncio.sleep(0.4)        # let the click on the card finish before watching input again
            self._asking = False

    async def _run(self, task: str, guide: bool, spec: Optional[str] = None) -> str:
        if VENDOR not in sys.path:
            sys.path.insert(0, VENDOR)
        from freefall.act.backend import make_input_backend
        from freefall.act.executor import Executor
        from freefall.act.focus import make_front_app
        from freefall.brain import Brain, BrainConfig
        from freefall.capture.backends import make_backend
        from freefall.capture.capturer import Capturer
        from freefall.capture.displays import cursor_position, pick_display
        from freefall.capture.gate import ChangeGate
        from freefall.capture.ring import FrameRing
        from freefall.clock import SessionClock
        from freefall.config import load_config
        from freefall.decide import get_decider
        from freefall.providers import get_provider
        from freefall.providers._http import aclose_all
        from freefall.safety import KillSwitch, SafetyGate

        cfg = load_config()
        # small targets need a sharp picture, and careful answers need room
        cfg.max_edge, cfg.jpeg_quality = max(cfg.max_edge, 1920), max(cfg.jpeg_quality, 85)
        cfg.max_tokens = max(cfg.max_tokens, 1500)
        provider_spec = str(spec or self.cfg.get("provider") or DEFAULT_PROVIDER)
        provider = get_provider(provider_spec, cfg)
        decider = get_decider(str(self.cfg.get("decider") or f"structured:{provider_spec}"), cfg)
        live = not guide and not self.cfg.get("dry_run", False)
        clock = SessionClock()
        killswitch = self._killswitch = KillSwitch()
        executor = Executor(make_input_backend(live), clock, killswitch, live=live)
        ring = FrameRing(cfg.ring_size)
        capturer = Capturer(make_backend("auto", None), pick_display(cfg.display), clock, ring, fps=cfg.fps,
                            max_edge=cfg.max_edge, jpeg_quality=cfg.jpeg_quality,
                            gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s))
        brain = Brain(
            provider=provider, decider=decider, ring=ring, executor=Sink(executor, self.draw.emit, self.say.emit),
            gate=SafetyGate(decider, threshold=cfg.risk_threshold, timeout_s=cfg.risk_timeout_s,
                            mode=cfg.risk_check, confirm=self._ask, live=live, confirmations=True,
                            fast_path=cfg.risk_fast_path),
            clock=clock, killswitch=killswitch, printer=lambda m: print(f"  hands   : {m}"),
            cursor=cursor_position, front_app=make_front_app() if live else None,
            config=BrainConfig(guide=guide, dry_run=not live, max_seconds=cfg.max_seconds,
                               max_turns=cfg.turns_for("drive" if live else "dry-run"),
                               max_tokens=cfg.max_tokens))
        monitor = None
        try:
            if live:                        # Esc twice stops, your own mouse or keys pause
                from freefall.act.interrupt import UserInputMonitor
                loop = asyncio.get_running_loop()

                def on_input(kind, keycode=None, at=None):
                    if not self._asking:
                        loop.call_soon_threadsafe(brain.interrupt, f"user {kind}", keycode, at or time.monotonic())

                monitor = UserInputMonitor(killswitch, on_user_input=on_input).start()
                brain.user_idle = monitor.idle_for
                if monitor.error:
                    return "I won't take control: the Esc stop key could not be set up."
            capturer.start()
            result = await brain.run(task)
            if result.status in ("done", "asked"):
                if guide:
                    return ""
                summary = result.summary or "Done."
                if refused(summary, result.commands):
                    return REFUSED + summary
                return summary
            why = result.error or result.status
            if can_fall_back(why, result.commands, killswitch.stopped):
                return FALLBACK + why
            return f"I stopped: {why}"
        finally:
            executor.release_all()
            capturer.stop()
            if monitor:
                monitor.stop()
            await aclose_all()
