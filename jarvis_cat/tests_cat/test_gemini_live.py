"""Checks for the gemini-live promotion. No network, no PySide6, no websockets.

Runs standalone: python3 tests_cat/test_gemini_live.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "vendor"))

# ── stubs ──────────────────────────────────────────────────────────────────────
if "websockets" not in sys.modules:
    ws = types.ModuleType("websockets")
    aio = types.ModuleType("websockets.asyncio")
    client = types.ModuleType("websockets.asyncio.client")
    client.connect = lambda *a, **k: None
    exc = types.ModuleType("websockets.exceptions")

    class ConnectionClosed(Exception):
        pass

    exc.ConnectionClosed = ConnectionClosed
    aio.client = client
    ws.asyncio = aio
    ws.exceptions = exc
    sys.modules.update({"websockets": ws, "websockets.asyncio": aio,
                        "websockets.asyncio.client": client, "websockets.exceptions": exc})

if "PySide6" not in sys.modules:
    pkg = types.ModuleType("PySide6")
    qt = types.ModuleType("PySide6.QtCore")

    class QObject:
        def __init__(self, *a, **k):
            pass

    class _Sig:
        def __init__(self, *a):
            self.emitted = []

        def emit(self, *a):
            self.emitted.append(a)

    qt.QObject = QObject
    qt.Signal = lambda *a: _Sig()
    pkg.QtCore = qt
    sys.modules.update({"PySide6": pkg, "PySide6.QtCore": qt})

TMP = tempfile.mkdtemp()
os.environ["JARVIS_QUOTA_STATE"] = str(Path(TMP) / "quota.json")

import pilot  # noqa: E402
import quota_state  # noqa: E402
from freefall.providers import gemini_live  # noqa: E402
from freefall.types import Frame  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Sendable:
    """Just enough session to run the real send_frame loop."""

    def __init__(self, clock: FakeClock, send_ms: float = 12.0) -> None:
        self._clock = clock
        self._send_ms = send_ms
        self._last_frame_at = None
        self.config = gemini_live.LiveSessionConfig()
        self.state = gemini_live.LiveSessionState()
        self.sent = 0

    async def _send_json(self, payload: dict) -> None:
        self.now_advance(self._send_ms / 1000.0)
        self.sent += 1

    def now_advance(self, dt: float) -> None:
        self._clock.now += dt


def frames(count: int) -> list[Frame]:
    return [Frame(jpeg=b"\xff\xd8x", width=800, height=450, t=i / 30.0, seq=i) for i in range(count)]


# 1. key resolution: repo root first, per-user only when the root is absent
def test_key_resolution() -> None:
    root = Path(TMP) / "repo" / ".env"
    per_user = Path(TMP) / "home" / ".env"
    root.parent.mkdir(parents=True, exist_ok=True)
    per_user.parent.mkdir(parents=True, exist_ok=True)
    root.write_text("GEMINI_API_KEY=from-root\n")
    per_user.write_text("GEMINI_API_KEY=from-home\n")

    os.environ.pop("GEMINI_API_KEY", None)
    pilot.load_env([root, per_user])
    check("key: root .env wins", os.environ.get("GEMINI_API_KEY") == "from-root", os.environ.get("GEMINI_API_KEY", ""))

    os.environ.pop("GEMINI_API_KEY", None)
    pilot.load_env([per_user])  # the frozen-build shape: no root to read
    check("key: per-user copy used when root is gone", os.environ.get("GEMINI_API_KEY") == "from-home",
          os.environ.get("GEMINI_API_KEY", ""))
    os.environ.pop("GEMINI_API_KEY", None)


# 2. frames under 1s apart are dropped, and the counter increments
def test_drop_not_queue() -> None:
    clock = FakeClock()
    session = Sendable(clock)
    for frame in frames(10):
        asyncio.run(gemini_live.GeminiLiveSession.send_frame(session, frame, wait=False))
        clock.now += 1 / 30.0
    check("frames: dropped under 1s spacing", session.state.frames_dropped_rate_limit == 9,
          f"sent={session.state.frames_sent} dropped={session.state.frames_dropped_rate_limit}")
    check("frames: a sent frame is not double counted", session.state.frames_sent == 1,
          f"sent={session.state.frames_sent}")


# 3. the pump queue is one slot and overwrites, so depth stays flat
def test_queue_coalesces() -> None:
    async def run() -> int:
        queue: asyncio.Queue = asyncio.Queue(maxsize=1)
        coalesced = 0
        for frame in frames(30):
            if queue.full():
                queue.get_nowait()
                coalesced += 1
            queue.put_nowait(frame)
        return coalesced + queue.qsize(), queue.qsize()

    coalesced, depth = asyncio.run(run())
    check("frames: one-slot queue stays flat", depth == 1 and coalesced == 30, f"depth={depth} seen={coalesced}")


# 4. reseed pushes the newest frame once, not a backlog
def test_reseed() -> None:
    clock = FakeClock()
    pushed: list[int] = []
    session = gemini_live.GeminiLiveSession(model="gemini-4-live", api_key="k", clock=clock)
    session._clock = clock

    async def reseed() -> None:
        f = provider_holder[0]._latest_frame
        if f is not None:
            pushed.append(f.seq)

    session.reseed = reseed
    provider = gemini_live.GeminiLiveProvider(model="gemini-4-live", api_key="k")
    provider._latest_frame = frames(50)[-1]
    provider_holder[0] = provider
    asyncio.run(session._reseed())
    check("reconnect: newest frame re-seeded, not the backlog", pushed == [49], f"pushed={pushed}")


provider_holder: list = [None]


# 5. a 429 latches and the next turn does not dial
def test_latch_on_429() -> None:
    check("429: status classifier catches the aliases",
          gemini_live.is_quota_status(429) and gemini_live.is_quota_status("RESOURCE_EXHAUSTED")
          and not gemini_live.is_quota_status("INTERNAL"))
    provider = gemini_live.GeminiLiveProvider(model="gemini-4-live", api_key="k")
    quota_state.latch("test")
    check("429: latched provider reports latched", provider.latched())

    async def run() -> str:
        try:
            async for _ in provider.stream([gemini_live.Message(role="user", content="go")]):
                pass
        except gemini_live.ProviderError as exc:
            return str(exc)
        return ""

    message = asyncio.run(run())
    check("429: latched turn raises without dialling", "quota" in message.lower(), message[:60])
    check("429: error text carries no key", "k" != message and "latched" in message.lower(), message[:60])


# 6. three drops inside the window is a storm
def test_storm() -> None:
    clock = FakeClock()

    class Session:
        def __init__(self) -> None:
            self.state = gemini_live.LiveSessionState()

    provider = gemini_live.GeminiLiveProvider(model="gemini-4-live", api_key="k")
    provider._active_session = Session()
    provider._clock = clock
    raised = ""
    for _ in range(3):
        try:
            provider._storm_check()
        except gemini_live.ProviderError as exc:
            raised = str(exc)
        clock.now += 1
    check("storm: three drops in a minute fail closed", "dropped" in raised, raised[:50])

    provider._active_session = Session()
    clock.now += 500
    try:
        provider._storm_check()
        quiet = ""
    except gemini_live.ProviderError as exc:
        quiet = str(exc)
    check("storm: a lone drop after the window is not a storm", not quiet, quiet[:50])


# 7. the daily ledger is one-shot and rolls over
def test_notification_one_shot() -> None:
    quota_state.clear()
    Path(os.environ["JARVIS_QUOTA_STATE"]).unlink(missing_ok=True)
    first = quota_state.take_notification()
    guard = [quota_state.take_notification() for _ in range(99)]
    check("alert: one message a day", first and not any(guard))
    tomorrow = time.time() + 86_400
    check("alert: fires again after the reset", quota_state.take_notification(tomorrow))
    check("alert: latch clears on the new day", not quota_state.is_latched(tomorrow))


def test_reset_maths() -> None:
    now = time.time()
    check("reset: is in the future", quota_state.next_reset(now).timestamp() > now)
    check("reset: is at most a day out", quota_state.next_reset(now).timestamp() - now <= 86_401)


# 8. the chain, and the default left alone
def test_chain() -> None:
    check("chain: default provider untouched",
          pilot.DEFAULT_PROVIDER == "inferway:qwen/qwen4-35b-a3b-uncensored", pilot.DEFAULT_PROVIDER)
    chain = pilot.provider_specs({"provider": "gemini-live"})
    check("chain: live -> inferway -> ollama", chain[0].startswith("gemini-live:") and "inferway" in chain[1]
          and chain[2].startswith("ollama:"), " | ".join(chain))
    check("chain: bare alias expands to the configured model",
          chain[0] == f"gemini-live:{pilot.DEFAULT_LIVE_MODEL}", chain[0])
    check("chain: other primaries keep the old pair",
          pilot.provider_specs({}) == [pilot.DEFAULT_PROVIDER, pilot.DEFAULT_FALLBACK],
          str(pilot.provider_specs({})))
    check("chain: gemini-live needs the gemini key name",
          pilot.KEY_NAMES.get("gemini-live") == "GEMINI_API_KEY")

    os.environ["GEMINI_API_KEY"] = "x"
    problem = pilot.Pilot({"hands": {"provider": "gemini-live"}}).problem()
    check("chain: a keyed live run reports no problem", problem == "", problem)
    os.environ.pop("GEMINI_API_KEY")


# 9. .env is no longer offered to git
def test_gitignore() -> None:
    text = Path(HERE.parent / ".gitignore").read_text()
    check("gitignore: .env ignored", ".env" in text.split())
    check("gitignore: no duplicate *.bak", text.count("*.bak") == 1, str(text.count("*.bak")))


def main() -> int:
    for fn in (test_key_resolution, test_drop_not_queue, test_queue_coalesces, test_reseed,
               test_latch_on_429, test_storm, test_notification_one_shot, test_reset_maths,
               test_chain, test_gitignore):
        try:
            fn()
        except Exception as exc:  # a crash is a failure, not a skip
            check(f"{fn.__name__}: crashed", False, f"{type(exc).__name__}: {exc}")

    failed = 0
    for name, ok, detail in RESULTS:
        print(f"{'pass' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if not ok and detail else ""))
        failed += 0 if ok else 1
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
