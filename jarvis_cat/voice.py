"""Hands-free conversation for the cat. No Qt in here.

  MicListener      the clap listener, plus a tap so the same mic stream feeds speech detection
  UtteranceDetector  finds the start and end of a spoken sentence and hands back a WAV clip
  Speaker          reads replies aloud with the OS voice (PowerShell / say / espeak), stoppable
  VoiceSession     listening -> busy -> speaking -> listening, with an idle timeout and a hang watchdog

Audio stays in memory. The only clip that leaves the machine is the sentence you spoke,
sent to Jarvis /api/transcribe, the same call the "Hold to talk" button already makes.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from collections import deque
from typing import Callable, Optional

import numpy as np

from .clap import BLOCK, SAMPLE_RATE, ClapListener

# Overridable in ~/.jarvis-cat.json under "voice". Merged in the controller, so config.py is untouched.
DEFAULTS: dict = {
    "speak": "auto",               # "auto" reads replies aloud after you spoke or while talking; true = always; false = never
    "auto_listen_on_summon": True,  # clap the cat out and it starts listening, no button needed
    "silence_ms": 900,             # quiet this long means you finished the sentence
    "min_speech_ms": 350,          # shorter than this is a cough or a click, not a sentence
    "idle_timeout_s": 30,          # nobody spoke for this long, so stop listening
    "busy_limit_s": 300,           # watchdog: a turn stuck this long is released
    "max_spoken_chars": 300,       # longer replies are trimmed for speech; the card keeps everything
    "engine": "jarvis",            # "jarvis" = the Camb.ai voice from your Jarvis server; "system" = this computer's voice
}

MAX_UTTERANCE_S = 20.0
PRE_ROLL_BLOCKS = 30                  # 300 ms kept from before speech was noticed
START_BLOCKS = 3                      # 30 ms above threshold starts an utterance


def pcm_to_wav(pcm: np.ndarray) -> bytes:
    pcm = np.clip(pcm, -1.0, 1.0)
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes((pcm * 32767).astype("<i2").tobytes())
    return out.getvalue()


class UtteranceDetector:
    """Energy based. The noise floor adapts, so a mic with heavy auto gain still works."""

    def __init__(self, silence_s: float = 0.9, min_speech_s: float = 0.35,
                 start_floor: float = 0.015, end_floor: float = 0.010) -> None:
        self.silence_s, self.min_speech_s = silence_s, min_speech_s
        self.start_floor, self.end_floor = start_floor, end_floor
        self.reset()

    def reset(self) -> None:
        self.noise = 0.01
        self.speaking = False
        self._hot = 0
        self._pre: deque = deque(maxlen=PRE_ROLL_BLOCKS)
        self._chunks: list = []
        self._voiced = 0
        self._last_voice = 0.0
        self._started = 0.0

    def feed(self, block: np.ndarray, now: float) -> Optional[bytes]:
        rms = float(np.sqrt(np.mean(np.square(block)))) if len(block) else 0.0
        if not self.speaking:
            self.noise = max(0.002, 0.98 * self.noise + 0.02 * min(rms, 0.2))
            self._pre.append(block.copy())
            if rms > max(self.start_floor, self.noise * 3.5):
                self._hot += 1
            else:
                self._hot = 0
            if self._hot >= START_BLOCKS:
                self.speaking, self._started, self._last_voice = True, now, now
                self._chunks, self._voiced = list(self._pre), self._hot
            return None
        self._chunks.append(block.copy())
        if rms > max(self.end_floor, self.noise * 2.2):
            self._last_voice = now
            self._voiced += 1
        ended = now - self._last_voice > self.silence_s
        too_long = now - self._started > MAX_UTTERANCE_S
        if not (ended or too_long):
            return None
        enough = self._voiced * BLOCK / SAMPLE_RATE >= self.min_speech_s
        pcm = np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype="float32")
        self.reset()
        return pcm_to_wav(pcm) if enough else None


class MicListener(ClapListener):
    """ClapListener with a tap: every block of mic audio also goes to `tap(block, now)`.

    Blocks are not delivered while push-to-talk is recording, which keeps the two paths apart.
    """

    tap: Optional[Callable[[np.ndarray, float], None]] = None

    def _audio(self, indata, frames, time_info, status) -> None:
        tap = self.tap
        if tap is not None and not self._capturing:
            try:
                tap(indata[:, 0].copy(), time.monotonic())
            except Exception:
                pass
        super()._audio(indata, frames, time_info, status)


# ---------------------------------------------------------------- speaking

def spoken_version(text: str, limit: int = 300) -> str:
    """Shorten a reply to something worth saying aloud. The full text stays on the card."""
    t = re.sub(r"```.*?```", " The code is on screen. ", text or "", flags=re.S)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)              # markdown links keep their words
    t = re.sub(r"https?://\S+", "a link", t)
    t = re.sub(r"[`*_#>|~]+", "", t)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= limit:
        return t
    cut, total = [], 0
    for sentence in re.split(r"(?<=[.!?])\s+", t):
        if total + len(sentence) > limit and cut:
            break
        cut.append(sentence)
        total += len(sentence) + 1
    out = " ".join(cut)[:limit].rstrip()
    return out + (" The rest is on screen." if len(out) < len(t) else "")


_PS_SPEAK = ("[Console]::InputEncoding=[Text.Encoding]::UTF8;"
             "Add-Type -AssemblyName System.Speech;"
             "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
             "$s.Speak([Console]::In.ReadToEnd())")


def tts_command() -> Optional[list]:
    """The OS speech command. Text goes in on stdin, never into the command line."""
    if sys.platform == "win32":
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_SPEAK]
    if sys.platform == "darwin":
        return ["say"]
    for exe, args in (("espeak-ng", ["--stdin"]), ("espeak", ["--stdin"]), ("spd-say", ["-e"])):
        path = shutil.which(exe)
        if path:
            return [path, *args]
    return None


def audio_playback_ok() -> bool:
    """True if this machine can decode and play the server's audio (needs the soundfile package)."""
    try:
        import sounddevice  # noqa: F401
        import soundfile  # noqa: F401
        return True
    except Exception:
        return False


def play_audio_bytes(raw: bytes, mime: str, should_stop: Callable[[], bool]) -> bool:
    """Decode FLAC/WAV/MP3 bytes and play them. Returns False if it could not, so the caller can fall back."""
    try:
        import sounddevice as sd
        import soundfile as sf
        data, rate = sf.read(io.BytesIO(raw), dtype="float32")
    except Exception:
        return False
    try:
        sd.play(data, rate)
    except Exception:
        return False
    end = time.monotonic() + len(data) / float(rate) + 1.5
    time.sleep(0.05)
    while time.monotonic() < end:
        if should_stop():
            sd.stop()
            return True
        try:
            if not sd.get_stream().active:
                break
        except Exception:
            pass
        time.sleep(0.03)
    sd.stop()
    return True


def server_voice(cfg: dict, timeout: float = 30.0) -> Callable[[str], Optional[tuple]]:
    """text -> (audio bytes, mime) from the Jarvis server's /api/tts (Camb.ai), or None.

    The server picks the voice: the one saved for your user in AI Settings, else its default.
    Three failures in a row (out of credits, server asleep) pauses it for two minutes so
    every reply is not delayed by a dead service. The caller falls back to the system voice.
    """
    import requests
    state = {"fails": 0, "until": 0.0}
    url = cfg["server_url"] + "/api/tts"
    user = cfg.get("user") or ""

    def fetch(text: str) -> Optional[tuple]:
        if time.monotonic() < state["until"]:
            return None
        try:
            r = requests.post(url, json={"text": text, "user": user}, timeout=timeout)
            kind = (r.headers.get("Content-Type") or "").lower()
            if r.status_code == 200 and r.content and not kind.startswith(("application/json", "text/")):
                state["fails"] = 0
                return r.content, kind
        except requests.RequestException:
            pass
        state["fails"] += 1
        if state["fails"] >= 3:
            state["fails"], state["until"] = 0, time.monotonic() + 120
        return None
    return fetch


class Speaker:
    """One utterance at a time. Plays the server's voice if given one, else the OS voice. stop() cuts it off."""

    def __init__(self, command: Optional[list] = None, fetch: Optional[Callable] = None,
                 player: Callable = play_audio_bytes) -> None:
        self.command = command if command is not None else tts_command()
        self.fetch, self.player = fetch, player
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._generation = 0
        self._busy = False

    @property
    def available(self) -> bool:
        return bool(self.command) or self.fetch is not None

    @property
    def speaking(self) -> bool:
        """True from the moment speak() is called (even while the audio is still being fetched) until it ends."""
        with self._lock:
            return self._busy or bool(self._proc and self._proc.poll() is None)

    def speak(self, text: str, on_done: Optional[Callable[[], None]] = None) -> bool:
        """Start talking in the background. on_done fires when it finishes; not when it is stopped."""
        text = (text or "").strip()
        if not text or not self.available:
            if on_done:
                on_done()
            return False
        self.stop()
        with self._lock:
            self._generation += 1
            gen = self._generation
            self._busy = True
        threading.Thread(target=self._run, args=(text, gen, on_done), daemon=True).start()
        return True

    def _current(self, gen: int) -> bool:
        with self._lock:
            return gen == self._generation

    def _run(self, text: str, gen: int, on_done: Optional[Callable[[], None]]) -> None:
        played = False
        if self.fetch is not None:
            try:
                got = self.fetch(text)
            except Exception:
                got = None
            if got and self._current(gen):
                try:
                    played = bool(self.player(got[0], got[1], lambda: not self._current(gen)))
                except Exception:
                    played = False
        if not played and self.command and self._current(gen):
            self._speak_with_os(text, gen)
        with self._lock:
            current = gen == self._generation
            if current:
                self._busy, self._proc = False, None
        if current and on_done:
            try:
                on_done()
            except Exception:
                pass

    def _speak_with_os(self, text: str, gen: int) -> None:
        kwargs: dict = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, **kwargs)
        except OSError:
            return
        with self._lock:
            if gen != self._generation:               # stopped before it even started
                proc.kill()
                return
            self._proc = proc
        try:
            proc.communicate(text.encode("utf-8"), timeout=90)
        except subprocess.TimeoutExpired:
            proc.kill()
        except OSError:
            pass

    def stop(self) -> None:
        with self._lock:
            self._generation += 1                     # the audio loop and any fetch see this and give up
            proc, self._proc = self._proc, None
            self._busy = False
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass


# ------------------------------------------------------------ phrases

_END = re.compile(r"^(?:ok(?:ay)?\s+)?(?:(?:that'?s|that is) (?:all|it|enough)|thanks?(?: you)?(?: jarvis)?|thank you(?: jarvis)?|"
                  r"goodbye|good ?bye|bye(?: bye)?|never ?mind|nothing|stop listening|go to sleep|"
                  r"end (?:the )?conversation|we'?re done|i'?m done|see you(?: later)?|that will be all)$", re.I)
_HUSH = re.compile(r"^(?:stop|stop talking|be quiet|quiet|shush|hush|shut up|enough|cancel|hold on|wait)$", re.I)
_START = re.compile(r"^(?:(?:let'?s|lets) (?:talk|chat|have a (?:chat|conversation))|talk to me|start listening|keep listening|"
                    r"listen to me|can we talk|i want to talk|talk with me)$", re.I)


def _norm(text: str) -> str:
    t = re.sub(r"^(?:hey |ok |okay )?jarvis[,\s]+", "", (text or "").strip().lower())
    return re.sub(r"[^\w' ]+", "", t).strip()


def stop_kind(text: str) -> Optional[str]:
    """'end' leaves the conversation, 'hush' only stops the talking, None is a normal request."""
    t = _norm(text)
    if _END.match(t):
        return "end"
    if _HUSH.match(t):
        return "hush"
    return None


def is_start_phrase(text: str) -> bool:
    return bool(_START.match(_norm(text)))


# ---------------------------------------------------------- the session

class VoiceSession:
    """listening -> busy (transcribing, thinking) -> speaking -> listening, until it ends.

    off        not in a conversation
    listening  waiting for you to say something
    busy       a sentence was captured; transcribing and waiting on Jarvis
    speaking   the cat is talking; the mic is deaf so it does not hear itself
    """

    def __init__(self, speaker: Speaker, on_utterance: Callable[[bytes], None],
                 on_end: Callable[[str], None], silence_s: float = 0.9, min_speech_s: float = 0.35,
                 idle_timeout_s: float = 30.0, busy_limit_s: float = 300.0) -> None:
        self.speaker = speaker
        self._on_utterance, self._on_end = on_utterance, on_end
        self.detector = UtteranceDetector(silence_s, min_speech_s)
        self.idle_timeout_s, self.busy_limit_s = idle_timeout_s, busy_limit_s
        self.state = "off"
        self._deadline = 0.0
        self._busy_since = 0.0
        self._deaf_until = 0.0
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        return self.state != "off"

    def start(self, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self.state = "listening"
            self._deadline = now + self.idle_timeout_s
            self._deaf_until = now + 0.3
            self.detector.reset()

    def end(self, reason: str = "stopped") -> None:
        with self._lock:
            was_active = self.state != "off"
            self.state = "off"
        self.speaker.stop()
        if was_active:
            self._on_end(reason)

    def feed(self, block: np.ndarray, now: float) -> None:
        """Called for every mic block, from the audio thread."""
        with self._lock:
            if self.state != "listening":
                return
            if now < self._deaf_until or self.speaker.speaking:
                return
            if now > self._deadline:
                timed_out = True
            else:
                timed_out = False
                wav = self.detector.feed(block, now)
                if wav:
                    self.state, self._busy_since = "busy", now
        if timed_out:
            self.end("idle")
        elif wav:
            self._on_utterance(wav)

    def mark_busy(self, now: Optional[float] = None) -> None:
        """A request is in flight (typed, spoken or push-to-talk), so stop listening for a new one."""
        with self._lock:
            if self.state != "off":
                self.state, self._busy_since = "busy", time.monotonic() if now is None else now

    def speaking_started(self) -> None:
        with self._lock:
            if self.state != "off":
                self.state = "speaking"
                self._busy_since = time.monotonic()

    def resume(self, now: Optional[float] = None) -> None:
        """Back to listening, with a short deaf spell so the end of the cat's voice is not heard."""
        now = time.monotonic() if now is None else now
        with self._lock:
            if self.state == "off":
                return
            self.state = "listening"
            self._deadline = now + self.idle_timeout_s
            self._deaf_until = now + 0.45
            self.detector.reset()

    def watchdog(self, now: Optional[float] = None) -> bool:
        """True if a stuck turn was force-released. Call every couple of seconds."""
        now = time.monotonic() if now is None else now
        with self._lock:
            stuck = self.state in ("busy", "speaking") and now - self._busy_since > self.busy_limit_s
        if stuck:
            self.speaker.stop()
            self.resume(now)
        return stuck
