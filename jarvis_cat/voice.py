"""voice.py - speak the first clause, not the whole sentence.

Behind JARVIS_VOICE=1. SAPI stays exactly where it is and stays the fallback;
this only ever *adds* an input path.

Two halves, both local:

  energy VAD  - decides speech vs silence on 30 ms frames. No model, no
                download, ~free. Also drives barge-in: talk while it talks and
                playback stops.
  partials    - faster-whisper over a rolling 3 s window while you are still
                speaking, re-decoded ~4x a second. The planner is handed the
                text at the first clause boundary (comma, "and", "then") or
                after 450 ms of silence, so a plan can start on "open edge and"
                instead of waiting for the full sentence.

Cost of that speed, stated plainly: a partial on a clipped half-sentence is
where a mishear becomes a wrong click. The presets below keep the bar at 2
words and a 0.35 confidence floor before a partial is allowed out, and the
caller is expected to re-plan on the final transcript anyway.
"""

from __future__ import annotations

import collections
import os
import queue
import threading
import time
from typing import Callable, Optional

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
