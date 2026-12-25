"""voice.py - Jarvis's ears and mouth.

Ears   UtteranceDetector cuts one spoken sentence out of the mic stream (adaptive noise
       floor, pre-roll, a silence tail, a hard cap); MicListener owns the microphone.
Mouth  Speaker plays the Jarvis voice fetched from the server (/api/tts, Camb.ai) and
       falls back to the system voice when the server has no audio.
State  VoiceSession is the hands-free conversation: listening -> busy -> listening, with
       an idle timeout and a watchdog for a turn that got stuck.
"""

from __future__ import annotations

import collections
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from typing import Callable, Optional

import numpy as np

SAMPLE_RATE = 16000
MAX_UTTERANCE_S = 15.0
DEFAULT_SILENCE_S = 0.7
DEFAULT_MIN_SPEECH_S = 0.25
PRE_ROLL_S = 0.30

DEFAULTS = {
    "engine": os.environ.get("JARVIS_VOICE_ENGINE", "jarvis"),   # "jarvis" (server) or "system"
    "speak": os.environ.get("JARVIS_SPEAK", "always"),              # "auto" | "always" | "never"
    "silence_ms": 700,
    "min_speech_ms": 250,
    "idle_timeout_s": 25.0,
    "busy_limit_s": 120.0,
    "max_spoken_chars": 500,
    "auto_listen_on_summon": True,
}


# --------------------------------------------------------------------------- ears

def _wav(pcm: np.ndarray) -> bytes:
    """float32 mono at 16 kHz -> 16-bit WAV bytes."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes((np.clip(pcm, -1.0, 1.0) * 32767).astype("<i2").tobytes())
    return out.getvalue()


class UtteranceDetector:
    """Block in, WAV out. One sentence per clip, cut on the pause after it."""

    def __init__(self, silence_s: float = DEFAULT_SILENCE_S, min_speech_s: float = DEFAULT_MIN_SPEECH_S,
                 pre_s: float = PRE_ROLL_S, max_s: float = MAX_UTTERANCE_S):
        self.silence_s = float(silence_s)
        self.min_speech_s = float(min_speech_s)
        self.pre_s = float(pre_s)
        self.max_s = float(max_s)
        self.reset()

    def reset(self) -> None:
        self._speaking = False
        self._pre: collections.deque = collections.deque()
        self._buf: list = []
        self._speech_s = 0.0
        self._silence_s = 0.0
        self._dur_s = 0.0
        self._floor: Optional[float] = None

    @property
    def speaking(self) -> bool:
        return self._speaking

    def feed(self, block, now: float = 0.0):
        x = np.asarray(block, dtype="float32").reshape(-1)
        if x.size == 0:
            return None
        dt = x.size / float(SAMPLE_RATE)
        rms = float(np.sqrt(np.mean(np.square(x))))
        if self._floor is None:
            self._floor = max(rms, 1e-4)
        loud = rms > max(self._floor * 3.0, 0.0015)

        if not self._speaking:
            # the floor follows quiet down fast and rises slowly, so a hum becomes the floor
            if rms < self._floor:
                self._floor += 0.25 * (rms - self._floor)
            elif not loud:
                self._floor += 0.0008 * (rms - self._floor)
            self._pre.append(x.copy())
            while len(self._pre) * dt > self.pre_s:
                self._pre.popleft()
            if loud:
                self._speaking = True
                self._buf = list(self._pre)
                self._pre.clear()
                self._speech_s = dt
                self._silence_s = 0.0
                self._dur_s = len(self._buf) * dt
            return None

        self._buf.append(x.copy())
        self._dur_s += dt
        if loud:
            self._speech_s += dt
            self._silence_s = 0.0
        else:
            self._silence_s += dt
        if self._dur_s >= self.max_s or self._silence_s >= self.silence_s:
            return self._finish()
        return None

    def _finish(self):
        buf, speech_s = self._buf, self._speech_s
        self._speaking = False
        self._buf = []
        self._speech_s = 0.0
        self._silence_s = 0.0
        self._dur_s = 0.0
        if not buf or speech_s < self.min_speech_s:
            return None
        return _wav(np.concatenate(buf))


class VoiceSession:
    """Hands-free conversation: listening -> busy (clip handed over) -> listening."""

    def __init__(self, speaker, on_utterance: Callable[[bytes], None],
                 on_end: Callable[[str], None], silence_s: float = DEFAULT_SILENCE_S,
                 min_speech_s: float = DEFAULT_MIN_SPEECH_S, idle_timeout_s: float = 25.0,
                 busy_limit_s: float = 120.0):
        self.speaker = speaker
        self.on_utterance = on_utterance
        self.on_end = on_end
        self.idle_timeout_s = float(idle_timeout_s)
        self.busy_limit_s = float(busy_limit_s)
        self._det = UtteranceDetector(silence_s=silence_s, min_speech_s=min_speech_s)
        self.state = "off"
        self._ambient: Optional[float] = None     # room noise, tracked while not listening
        self._last_activity = 0.0
        self._busy_since = 0.0

    @property
    def active(self) -> bool:
        return self.state != "off"

    @staticmethod
    def _now(now):
        return time.monotonic() if now is None else float(now)

    def start(self, now=None) -> None:
        if self.state != "off":
            return
        self._det.reset()
        self._det._floor = self._ambient
        self._last_activity = self._now(now)
        self.state = "listening"

    def resume(self, now=None) -> None:
        self._last_activity = self._now(now)
        if self.state == "busy":
            self._det.reset()
            self.state = "listening"

    def mark_busy(self, now=None) -> None:
        self.state = "busy"
        self._busy_since = self._now(now)

    def speaking_started(self, now=None) -> None:
        self.mark_busy(now)

    def feed(self, block, now=None) -> None:
        now = self._now(now)
        if self.state == "off":
            rms = float(np.sqrt(np.mean(np.square(np.asarray(block, dtype="float32"))))) if len(block) else 0.0
            if rms > 0.0:          # falls fast to the quiet level, climbs slowly through speech
                floor = self._ambient if self._ambient is not None else rms
                self._ambient = max(1e-4, floor + (0.25 if rms < floor else 0.002) * (rms - floor))
            return
        if self.speaker is not None and getattr(self.speaker, "speaking", False):
            return                                   # deaf while the cat talks
        if self.state != "listening":
            return
        wav = self._det.feed(block, now)
        if wav:
            self.state = "busy"
            self._busy_since = now
            try:
                self.on_utterance(wav)
            except Exception:
                pass
            return
        if self._det.speaking:
            self._last_activity = now
        elif self.idle_timeout_s and now - self._last_activity >= self.idle_timeout_s:
            self.end("idle")

    def watchdog(self, now=None) -> bool:
        now = self._now(now)
        if self.state == "busy" and now - self._busy_since >= self.busy_limit_s:
            try:
                self.speaker.stop()
            except Exception:
                pass
            self._det.reset()
            self.state = "listening"
            self._last_activity = now
            return True
        return False

    def end(self, why: str = "done") -> None:
        if self.state == "off":
            return
        self.state = "off"
        try:
            self.speaker.stop()
        except Exception:
            pass
        self._det.reset()
        try:
            self.on_end(why)
        except Exception:
            pass


# --------------------------------------------------------------------------- phrases

_PUNCT = re.compile(r"[^a-z0-9' ]+")
_SPACE = re.compile(r"\s+")


def _norm_phrase(text: str) -> str:
    t = (text or "").lower().replace("\u2019", "'")
    t = _PUNCT.sub(" ", t)
    t = _SPACE.sub(" ", t).strip()
    for lead in ("hey jarvis ", "ok jarvis ", "jarvis "):
        if t.startswith(lead):
            t = t[len(lead):]
            break
    return t.strip()


_END_PHRASES = {
    "that's all", "thats all", "that is all", "that's it", "thats it", "that is it",
    "thanks", "thank you", "thank you jarvis", "thanks jarvis", "thank you so much",
    "goodbye", "good bye", "bye", "bye bye", "see you", "never mind", "nevermind",
    "stop listening", "end conversation", "we're done", "we are done", "i'm done", "im done",
}
_HUSH_PHRASES = {
    "stop", "stop talking", "be quiet", "quiet", "shut up", "shut up jarvis", "silence",
    "hush", "enough", "stop it",
}
_START_PHRASES = {
    "let's talk", "lets talk", "talk to me", "start listening", "start a conversation",
    "can we talk", "can we chat", "are you there", "listen", "let's chat", "lets chat",
}


def stop_kind(text: str):
    """'end' ends the conversation, 'hush' just stops the talking, None means keep going."""
    t = _norm_phrase(text)
    if not t:
        return None
    if t in _END_PHRASES:
        return "end"
    if t in _HUSH_PHRASES:
        return "hush"
    return None


def is_start_phrase(text: str) -> bool:
    return _norm_phrase(text) in _START_PHRASES


_FENCE = re.compile(r"```.*?```", re.S)
_URL = re.compile(r"https?://\S+")
_TICKS = re.compile(r"`([^`]*)`")
_MD = re.compile(r"(\*\*|__|\*|_|~~)")


def spoken_version(text: str, max_chars: Optional[int] = None) -> str:
    """Strip what cannot be read aloud: code blocks, links, markdown marks."""
    out = _FENCE.sub(" code is on screen. ", text or "")
    out = _URL.sub("a link", out)
    out = _TICKS.sub(r"\1", out)
    out = _MD.sub("", out)
    out = re.sub(r"^\s{0,3}#{1,6}\s*", "", out, flags=re.M)
    out = re.sub(r"^\s{0,3}[-+*]\s+", "", out, flags=re.M)
    out = _SPACE.sub(" ", out).strip()
    if max_chars and len(out) > max_chars:
        cut = out[:max_chars]
        cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:.-")
        out = (cut + ". The rest is on screen.").strip()
    return out


# --------------------------------------------------------------------------- mouth

def tts_command():
    """The system voice, as a command that reads its text from stdin."""
    if sys.platform.startswith("win"):
        ps = ("Add-Type -AssemblyName System.Speech; "
              "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$t = [Console]::In.ReadToEnd(); $s.Speak($t)")
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]
    if sys.platform == "darwin" and shutil.which("say"):
        return ["say", "-f", "-"]
    for name in ("espeak-ng", "espeak"):
        exe = shutil.which(name)
        if exe:
            return [exe, "--stdin"]
    return None


def audio_playback_ok() -> bool:
    try:
        import soundfile  # noqa: F401
        import sounddevice  # noqa: F401
        return True
    except Exception:
        return False


def _play(raw: bytes, mime: str, should_stop: Callable[[], bool]) -> bool:
    try:
        import soundfile as sf
        import sounddevice as sd
    except Exception:
        return False
    try:
        data, rate = sf.read(io.BytesIO(raw), dtype="float32")
    except Exception:
        return False
    try:
        sd.play(data, rate)
        while True:
            stream = sd.get_stream()
            if stream is None or not stream.active:
                break
            if should_stop():
                sd.stop()
                return True
            time.sleep(0.02)
    except Exception:
        return False
    return True


def server_voice(cfg: dict):
    """fetch(text) -> (audio bytes, mime) from the Jarvis server, or None.

    After three failures in a row it stays quiet for a while instead of hammering a
    server that is down.
    """
    if not (cfg.get("server_url") or ""):
        return None
    user = cfg.get("user") or ""
    state = {"fails": 0, "pause_until": 0.0}

    def fetch(text: str):
        # Read the address per call: boot can switch hosts after a preflight, and
        # a closure that captured the old one kept asking the wrong server for audio.
        base = (cfg.get("server_url") or "").rstrip("/")
        if not base:
            return None
        if time.time() < state["pause_until"]:
            return None
        body = json.dumps({"text": text, "user": user}).encode("utf-8")
        req = urllib.request.Request(base + "/api/tts", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                mime = (resp.headers.get("Content-Type") or "audio/flac").split(";")[0].strip()
                raw = resp.read()
            if not raw or not mime.startswith("audio"):
                raise ValueError("not audio")
            state["fails"] = 0
            return raw, mime
        except Exception:
            state["fails"] += 1
            if state["fails"] >= 3:
                state["pause_until"] = time.time() + 30.0
            return None

    return fetch


class Speaker:
    """Speak text: the Jarvis voice when the server gives audio, the system voice otherwise."""

    def __init__(self, command=None, fetch: Optional[Callable[[str], object]] = None, player=None):
        self._command = list(command) if command else None
        self.fetch = fetch
        self._player = player
        self.speaking = False
        self._lock = threading.RLock()
        self._gen = 0
        self._proc: Optional[subprocess.Popen] = None
        self._stop_evt = threading.Event()
        self._done_cb = None

    @property
    def available(self) -> bool:
        return bool(self.fetch is not None or self._command or tts_command())

    def _command_now(self):
        return self._command or tts_command()

    def speak(self, text: str, on_done: Optional[Callable[[], None]] = None) -> bool:
        text = (text or "").strip()
        if not text:
            if on_done:
                on_done()
            return False
        command = self._command_now()
        if self.fetch is None and not command:
            if on_done:
                on_done()
            return False
        with self._lock:
            self._gen += 1
            gen = self._gen
            try:
                self._stop_evt.set()
            except Exception:
                pass
            proc, self._proc = self._proc, None
            stop_evt = threading.Event()
            self._stop_evt = stop_evt
            self._done_cb = on_done
            self.speaking = True
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        threading.Thread(target=self._run, args=(gen, text, command, stop_evt),
                         name="speaker", daemon=True).start()
        return True

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
            try:
                self._stop_evt.set()
            except Exception:
                pass
            proc, self._proc = self._proc, None
            self._done_cb = None
            self.speaking = False
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass

    def _run(self, gen: int, text: str, command, stop_evt: threading.Event) -> None:
        played = False
        try:
            if self.fetch is not None:
                try:
                    audio = self.fetch(text)
                except Exception:
                    audio = None
                if gen != self._gen:
                    return
                if audio and not stop_evt.is_set():
                    if isinstance(audio, (tuple, list)) and len(audio) == 2:
                        raw, mime = audio[0], audio[1] or "audio/flac"
                    else:
                        raw, mime = audio, "audio/flac"
                    player = self._player or _play
                    try:
                        played = bool(player(raw, mime, stop_evt.is_set))
                    except Exception:
                        played = False
            if not played and command and not stop_evt.is_set() and gen == self._gen:
                self._run_command(gen, command, text, stop_evt)
        finally:
            self._finish(gen, stop_evt)

    def _run_command(self, gen: int, command, text: str, stop_evt: threading.Event) -> bool:
        try:
            flags = 0x08000000 if sys.platform.startswith("win") else 0   # no PowerShell flash
            proc = subprocess.Popen(command, stdin=subprocess.PIPE,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=flags)
        except Exception:
            return False
        with self._lock:
            if gen != self._gen or stop_evt.is_set():
                try:
                    proc.kill()
                except Exception:
                    pass
                return False
            self._proc = proc
        try:
            proc.communicate(input=text.encode("utf-8", "replace"))
        except Exception:
            pass
        with self._lock:
            if self._proc is proc:
                self._proc = None
        return not stop_evt.is_set()

    def _finish(self, gen: int, stop_evt: threading.Event) -> None:
        cb = None
        with self._lock:
            if gen == self._gen:
                self.speaking = False
                if not stop_evt.is_set():
                    cb, self._done_cb = self._done_cb, None
                else:
                    self._done_cb = None
        if cb is not None:
            try:
                cb()
            except Exception:
                pass


class MicListener:
    """The clap listener, plus a per-block tap the voice session and wake word read."""

    def __init__(self, *args, **kwargs):
        from .clap import ClapListener
        self._inner = ClapListener(*args, **kwargs)
        self._inner_audio = self._inner._audio     # the real handler, before it is wrapped
        self.tap = None

    def start(self) -> bool:
        # ClapListener.start hands the stream self._audio, so the wrapper has to be
        # that attribute by then: otherwise tap is never called and the session and
        # the wake word never hear anything.
        self._inner._audio = self._audio
        return self._inner.start()

    def stop(self) -> None:
        self._inner.stop()

    def start_capture(self) -> None:
        self._inner.start_capture()

    def stop_capture(self) -> bytes:
        return self._inner.stop_capture()

    def _audio(self, indata, frames, time_info, status) -> None:
        if self.tap is not None:
            try:
                self.tap(indata[:, 0].copy(), time.monotonic())
            except Exception:
                pass
        self._inner_audio(indata, frames, time_info, status)


# --------------------------------------------------------------------------- legacy VAD


SAMPLE_RATE = 16000
BLOCK = 480                      # 30 ms at 16 kHz
SPEECH_RMS = float(os.environ.get("JARVIS_VAD_RMS", "480"))
MIN_SPEECH_MS = 180
PARTIAL_AFTER_MS = 120
SILENCE_END_MS = 700
PARTIAL_HOLD_MS = 250
CLAUSE_SILENCE_MS = 450
MIN_PARTIAL_WORDS = 2
MIN_PARTIAL_CONF = 0.35
CLAUSE_WORDS = ("and", "then", "but", "so", "open ", "go to ")
CLAUSE_CHARS = (",", ";", ":")

STOP_PLAYBACK = threading.Event()


def enabled() -> bool:
    return os.environ.get("JARVIS_VOICE", "0").strip().lower() in ("1", "true", "yes", "on")


def _rms(block: bytes) -> float:
    if not block:
        return 0.0
    total = 0
    count = len(block) // 2
    for index in range(0, len(block) - 1, 2):
        sample = int.from_bytes(block[index:index + 2], "little", signed=True)
        total += sample * sample
    return (total / max(1, count)) ** 0.5


class VAD:
    """Frame classifier with hangover, so a consonant gap is not an end."""

    def __init__(self, threshold: float = SPEECH_RMS):
        self.threshold = threshold
        self.hangover = 0
        self.speaking = False

    def feed(self, block: bytes) -> bool:
        loud = _rms(block) >= self.threshold
        if loud:
            self.hangover = 8            # 240 ms
            self.speaking = True
        elif self.hangover:
            self.hangover -= 1
        else:
            self.speaking = False
        return loud


class _Capture:
    """sounddevice first, pyaudio second, silence if neither is installed."""

    def __init__(self, on_block: Callable[[bytes], None]):
        self.on_block = on_block
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.backend = "none"

    def start(self) -> "Capture":
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="vad-in", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(1.0)

    def _run(self) -> None:
        try:
            import sounddevice as sd  # type: ignore

            self.backend = "sounddevice"
            with sd.RawInputStream(
                samplerate=SAMPLE_RATE, blocksize=BLOCK, dtype="int16",
                channels=1, callback=self._sd_cb,
            ):
                while not self._stop.is_set():
                    self._stop.wait(0.05)
            return
        except Exception:
            pass

        try:
            import pyaudio  # type: ignore

            self.backend = "pyaudio"
            audio = pyaudio.PyAudio()
            stream = audio.open(
                format=pyaudio.paInt16, channels=1, rate=SAMPLE_RATE,
                input=True, frames_per_buffer=BLOCK,
            )
            while not self._stop.is_set():
                try:
                    self.on_block(stream.read(BLOCK, exception_on_overflow=False))
                except Exception:
                    self._stop.wait(0.02)
            stream.stop_stream()
            stream.close()
            audio.terminate()
        except Exception:
            self.backend = "silent"
            while not self._stop.is_set():
                self._stop.wait(0.05)

    def _sd_cb(self, indata, frames, time_info, status) -> None:  # noqa: ANN001
        self.on_block(bytes(indata))


class Listener:
    """VAD + rolling decode -> partial transcripts to a callback."""

    def __init__(
        self,
        on_partial: Callable[[str, bool], None],
        model_size: str = "base.en",
        device: str = "cpu",
    ):
        self.on_partial = on_partial
        self.model_size = model_size
        self.device = device
        self.vad = VAD()
        self.audio: "queue.Queue[bytes]" = queue.Queue()
        self.window: collections.deque = collections.deque(maxlen=int(3 * SAMPLE_RATE / BLOCK))
        self._stop = threading.Event()
        self._model = None
        self._capture: Optional[_Capture] = None
        self._decoder: Optional[threading.Thread] = None
        self.speech_ms = 0
        self.last_partial = ""
        self.last_voice = 0.0
        self.partials = 0
        self.finals = 0
        self.downloaded = False

    # -- model ---------------------------------------------------------
    def load(self) -> bool:
        if self._model is not None:
            return True
        try:
            from faster_whisper import WhisperModel  # type: ignore

            self._model = WhisperModel(self.model_size, device=self.device, compute_type="int8")
            self.downloaded = True
            return True
        except Exception:
            return False

    # -- lifecycle -----------------------------------------------------
    def start(self) -> "Listener":
        self.load()
        self._capture = _Capture(self._on_block).start()
        self._decoder = threading.Thread(target=self._decode_loop, name="vad-out", daemon=True)
        self._decoder.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._capture:
            self._capture.stop()
        if self._decoder:
            self._decoder.join(1.0)

    def _on_block(self, block: bytes) -> None:
        self.audio.put(block)

    # -- main loop -----------------------------------------------------
    def _decode_loop(self) -> None:
        import numpy as np

        pending = b""
        last_decode = 0.0
        while not self._stop.is_set():
            try:
                block = self.audio.get(timeout=0.1)
            except queue.Empty:
                continue

            loud = self.vad.feed(block)
            pending += block

            if loud:
                self.last_voice = time.monotonic()
                self.speech_ms += 30
                STOP_PLAYBACK.set()          # barge-in
            elif self.vad.speaking:
                pass
            else:
                STOP_PLAYBACK.clear()

            # sliding 3 s window of raw samples
            samples = np.frombuffer(block, dtype=np.int16)
            for value in samples[::10]:
                self.window.append(int(value))

            now = time.monotonic()
            quiet_ms = (now - self.last_voice) * 1000 if self.last_voice else 9999
            speaking = self.vad.speaking

            wants = (
                self.speech_ms >= PARTIAL_AFTER_MS
                and self._model is not None
                and (now - last_decode) * 1000 >= PARTIAL_HOLD_MS
            )
            if wants and speaking:
                last_decode = now
                text, conf = self._decode()
                if text and self._clause(text, conf):
                    self._emit(text, False)
            elif not speaking and self.speech_ms and quiet_ms >= SILENCE_END_MS:
                text, conf = self._decode()
                if text:
                    self._emit(text, True)
                self.speech_ms = 0
                self.window.clear()
                pending = b""
                last_decode = 0.0

    def _decode(self):
        if not self.window:
            return "", 0.0
        import numpy as np

        audio = np.array(list(self.window), dtype=np.int16).astype("float32") / 32768.0
        try:
            segments, _info = self._model.transcribe(
                audio, language="en", beam_size=1, condition_on_previous_text=False,
                vad_filter=False,
            )
        except Exception:
            return "", 0.0
        text, conf = "", 1.0
        for segment in segments:
            text += segment.text
            conf = min(conf, getattr(segment, "avg_logprob", 0.0))
        text = text.strip()
        return text, max(0.0, 1.0 + conf)

    def _clause(self, text: str, conf: float) -> bool:
        if text == self.last_partial:
            return False
        if len(text.split()) < MIN_PARTIAL_WORDS or conf < MIN_PARTIAL_CONF:
            return False
        low = text.lower()
        boundary = low.endswith(CLAUSE_CHARS) or any(low.endswith(" " + w) or f" {w} " in low[-18:] for w in CLAUSE_WORDS)
        quiet = self.last_voice and (time.monotonic() - self.last_voice) * 1000 >= CLAUSE_SILENCE_MS
        return bool(boundary or quiet)

    def _emit(self, text: str, final: bool) -> None:
        if not final:
            self.last_partial = text
            self.partials += 1
        else:
            self.finals += 1
            self.last_partial = ""
        try:
            self.on_partial(text, final)
        except Exception:
            pass

    def stats(self) -> dict:
        return {
            "backend": self._capture.backend if self._capture else "none",
            "model": "loaded" if self._model else "absent",
            "partials": self.partials, "finals": self.finals,
            "speech_ms": self.speech_ms,
        }


def should_keep_playing() -> bool:
    """SAPI wrapper checks this between words for barge-in."""
    return not STOP_PLAYBACK.is_set()


if __name__ == "__main__":
    def show(text: str, final: bool) -> None:
        print(("FINAL  " if final else "partial") + f"  {text}")

    listener = Listener(show).start()
    print("speak; ctrl-c to stop. backend follows in a moment.")
    try:
        while True:
            time.sleep(1.0)
            print(listener.stats(), end="\r")
    except KeyboardInterrupt:
        listener.stop()
