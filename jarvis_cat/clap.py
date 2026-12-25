"""Double-clap detection.

Audio is analysed in memory only and never stored or sent anywhere, except
for the short clip you record on purpose with the mic button in the command bar.

A clap has to pass five checks, in this order:
  1. onset   : a sudden jump over the room, not a slow rise
  2. quiet   : the 50 ms before it were quiet (speech never is)
  3. shape   : broadband, mid-high pitched, not tonal (rejects voice, thumps, snaps)
  4. decay   : silent again 70-100 ms later (rejects words, music)
  5. pairing : two claps of similar loudness, min_gap..max_gap apart, with
               nothing else loud in between

Anything loud that fails a check cancels a pending first clap, so
"clap, talk, clap" never fires.
"""

from __future__ import annotations

import io
import threading
import time
import wave
from collections import deque
from typing import Callable, Optional

import numpy as np

SAMPLE_RATE = 16000
BLOCK_MS = 10
BLOCK = SAMPLE_RATE * BLOCK_MS // 1000          # 160 samples
MAX_CAPTURE_S = 20
EVAL_BLOCKS = 10                 # 100 ms window after the onset
BODY_BLOCKS = 3                  # first 30 ms are the spectral sample
PRE_BLOCKS = 5                   # 50 ms of quiet required before the onset
FFT_SIZE = 512
FREQS = np.fft.rfftfreq(FFT_SIZE, 1.0 / SAMPLE_RATE)
HANN = np.hanning(BODY_BLOCKS * BLOCK)
BAND_EDGES = np.arange(300, 7501, 250)   # 29 bands for the flatness measure

# Clap shape limits. Tuned on synthetic audio, adjustable with --test-mic.
MAX_LOW_FRAC = 0.50              # share of energy under 500 Hz (voice, knocks)
MIN_CENTROID = 450.0             # Hz, below this is a thump or a vowel
MAX_CENTROID = 7000.0            # Hz, above this is a key click or tick
MIN_FLATNESS = 0.0               # tonal sounds (voice, whistles, snaps) sit lower
MAX_TAIL = 0.25                  # tail rms must fall under this share of the peak
MAX_PRE = 0.20                   # pre-onset rms must stay under this share of the peak
MIN_DECAY_MS = 2.0               # ms for the burst to fall 12 dB; snaps ring shorter than this
MAX_LOUD_BLOCKS = 5              # blocks above 30% of peak, out of the first 10
MIN_LOUD_BLOCKS = 2              # a click is one block; a clap is at least two
REJECT_HOLD_S = 0.35             # quiet needed after a rejected sound before a clap can start a pair
PEAK_MATCH = 1.5                 # two claps may differ in loudness by at most this factor
ABS_PEAK = 0.09                  # per unit sensitivity; a skim or a light tap sits under it


def decay_ms(window: np.ndarray) -> float:
    """Milliseconds from the envelope peak until it drops under 25% of the peak (2 ms steps)."""
    hop = SAMPLE_RATE // 500                     # 2 ms windows, steady on low-pitched claps
    x = window[:int(0.06 * SAMPLE_RATE)]
    env = np.array([np.sqrt(np.mean(x[i:i + hop] ** 2)) for i in range(0, len(x) - hop, hop)])
    peak_i = int(np.argmax(env))
    below = np.nonzero(env[peak_i + 1:] < 0.25 * env[peak_i])[0]
    return float(2 * (below[0] + 1)) if below.size else 60.0


def analyze(body: np.ndarray) -> dict:
    """Spectral shape of the first 30 ms of an onset."""
    x = (body - float(np.mean(body))) * HANN
    power = np.abs(np.fft.rfft(x, n=FFT_SIZE)) ** 2
    voice = (FREQS >= 80) & (FREQS <= 8000)
    total = float(np.sum(power[voice])) + 1e-18
    low = float(np.sum(power[(FREQS >= 80) & (FREQS < 500)]))
    centroid = float(np.sum(FREQS[voice] * power[voice]) / total)
    bands = np.array([np.sum(power[(FREQS >= lo) & (FREQS < hi)])
                      for lo, hi in zip(BAND_EDGES[:-1], BAND_EDGES[1:])]) + 1e-18
    flatness = float(np.exp(np.mean(np.log(bands))) / np.mean(bands))
    return {"low_frac": low / total, "centroid": centroid, "flatness": flatness}


class ClapDetector:
    def __init__(self, sensitivity: float = 1.0, min_gap: float = 0.16,
                 max_gap: float = 0.45, cooldown: float = 1.5,
                 trace: Optional[Callable[[str], None]] = None,
                 min_decay_ms: Optional[float] = None,
                 profile: Optional[dict] = None,
                 peak_match: Optional[float] = None,
                 min_loud_blocks: Optional[int] = None) -> None:
        sens = max(0.2, float(sensitivity))
        self.lim = {"low_max": MAX_LOW_FRAC, "cen_min": MIN_CENTROID, "cen_max": MAX_CENTROID,
                    "flat_min": MIN_FLATNESS, "decay_min": MIN_DECAY_MS}
        self.collector: Optional[Callable[[dict], None]] = None
        claps: dict = {}
        if profile is None:
            try:
                from . import config
                claps = config.load()["claps"]
                profile = dict(claps.get("profile") or {})
                if "min_decay_ms" in claps:
                    profile.setdefault("decay_min", claps["min_decay_ms"])
            except Exception:
                profile = {}
        # The pair limits can be tuned from config without editing this file.
        if peak_match is None:
            peak_match = claps.get("peak_match")
        if min_loud_blocks is None:
            min_loud_blocks = claps.get("min_loud_blocks")
        self.lim.update({k: float(v) for k, v in profile.items() if k in self.lim})
        if min_decay_ms is not None:
            self.lim["decay_min"] = float(min_decay_ms)
        self.abs_peak = ABS_PEAK / sens  # a clap must peak above this
        self.ratio = 5.0 / sens          # and exceed the noise floor by this factor
        self.min_gap, self.max_gap, self.cooldown = min_gap, max_gap, cooldown
        self.peak_match = float(peak_match) if peak_match else PEAK_MATCH
        self.min_loud_blocks = int(min_loud_blocks) if min_loud_blocks else MIN_LOUD_BLOCKS
        self.trace = trace
        self.floor = 0.004
        self._calibrating = 30           # first 300 ms only measure the room
        self._state = "idle"
        self._history: deque = deque(maxlen=PRE_BLOCKS)   # recent block rms values
        self._window: list = []          # raw blocks since onset
        self._pre_rms = 0.0
        self._onset_t = 0.0
        self._settle_since = 0.0
        self._last_clap: Optional[float] = None
        self._last_peak = 0.0
        self._deaf_until = 0.0
        self._last_reject_t = -10.0

    def _say(self, msg: str) -> None:
        if self.trace:
            self.trace(msg)

    def feed(self, block: np.ndarray, now: float) -> bool:
        """Feed one block of float samples in [-1, 1]. True on a double clap."""
        rms = float(np.sqrt(np.mean(np.square(block)))) + 1e-9
        peak = float(np.max(np.abs(block)))

        if self._calibrating:
            self._calibrating -= 1
            self.floor = 0.9 * self.floor + 0.1 * max(rms, 0.001)
            self._history.append(rms)
            return False

        if now < self._deaf_until:
            self._history.append(rms)
            return False

        if self._state == "idle":
            if rms < self.floor * 2.5:
                self.floor = 0.985 * self.floor + 0.015 * rms
            baseline = float(np.median(self._history)) if self._history else self.floor
            strong = peak >= max(self.abs_peak, self.floor * self.ratio * 2.5)
            loud = (strong and rms >= self.abs_peak * 0.15
                    and rms >= 3.0 * max(baseline, self.floor))
            self._history.append(rms)
            if loud:
                self._state, self._onset_t, self._pre_rms = "track", now, baseline
                self._window = [block.copy()]
            elif strong and baseline > self.floor * 3.0:
                self._reject(now, "slow rise on top of ongoing sound (speech or music)")
            return False

        if self._state == "track":
            self._window.append(block.copy())
            self._history.append(rms)
            if len(self._window) < EVAL_BLOCKS:
                return False
            return self._judge(now)

        self._history.append(rms)
        if self._state == "settle":
            quiet = rms < max(self.floor * 3.0, self.abs_peak * 0.2)
            if not quiet:
                self._last_reject_t = now        # still noisy: keep the hold running
            if quiet or now - self._settle_since > 0.6:
                self._state = "idle"
        return False

    def _reject(self, now: float, why: str) -> None:
        self._say(f"reject  {why}")
        self._last_clap = None           # anything loud and wrong cancels a pending clap
        self._last_reject_t = now
        self._state, self._settle_since = "settle", now

    def _judge(self, now: float) -> bool:
        blocks = self._window
        self._window = []
        rms = np.array([float(np.sqrt(np.mean(np.square(b)))) for b in blocks])
        peak_rms = float(np.max(rms[:BODY_BLOCKS + 1])) + 1e-9
        peak_amp = float(max(np.max(np.abs(b)) for b in blocks))
        body = np.concatenate(blocks[:BODY_BLOCKS]).astype("float64")
        f = analyze(body)
        decay = decay_ms(np.concatenate(blocks[:6]).astype("float64"))
        info = (f"peak {peak_amp:0.2f}  centroid {f['centroid']:0.0f} Hz  low {f['low_frac']:0.2f}  "
                f"flat {f['flatness']:0.2f}  decay {decay:0.0f} ms")

        lim = self.lim
        if self._pre_rms > max(MAX_PRE * peak_rms, 2.5 * self.floor):
            return self._fail(now, f"not quiet before ({info})")
        tail = float(np.max(rms[7:]))
        if tail > MAX_TAIL * peak_rms:
            return self._fail(now, f"did not die out, speech or music ({info})")
        loud_blocks = int(np.sum(rms > 0.3 * peak_rms))
        if loud_blocks > MAX_LOUD_BLOCKS:
            return self._fail(now, f"too long ({info})")
        if loud_blocks < self.min_loud_blocks:
            return self._fail(now, f"too short, a click not a clap ({info})")

        if self.collector is not None:           # calibration: record, never fire
            self.collector({**f, "decay": decay, "peak": peak_amp})
            self._state, self._settle_since = "settle", now
            self._say(f"heard   {info}")
            return False

        if f["low_frac"] > lim["low_max"] or f["centroid"] < lim["cen_min"]:
            return self._fail(now, f"too low, voice or thump ({info})")
        if f["centroid"] > lim["cen_max"] and f["flatness"] < 0.30:
            return self._fail(now, f"too sharp, snap or key click ({info})")
        if f["flatness"] < lim["flat_min"]:
            return self._fail(now, f"too tonal, voice or snap ({info})")
        if decay < lim["decay_min"]:
            return self._fail(now, f"rings too briefly, snap or tick ({info})")

        self._state, self._settle_since = "settle", now
        self._say(f"CLAP    {info}")
        return self._register(self._onset_t, now, peak_amp)

    def _fail(self, now: float, why: str) -> bool:
        self._reject(now, why)
        return False

    def _register(self, onset: float, now: float, peak_amp: float) -> bool:
        prev = self._last_clap
        if prev is not None:
            gap = onset - prev
            similar = (1.0 / self.peak_match <= peak_amp / max(self._last_peak, 1e-9) <= self.peak_match)
            if self.min_gap <= gap <= self.max_gap and similar:
                self._last_clap = None
                self._deaf_until = now + self.cooldown
                self._say("DOUBLE  clap")
                return True
            if gap < self.min_gap:
                return False
        if onset - self._last_reject_t < REJECT_HOLD_S:
            self._say("ignored clap too soon after other noise")
            return False
        self._last_clap, self._last_peak = onset, peak_amp
        return False


class ClapListener:
    """Owns the microphone stream. Also records push-to-talk clips."""

    def __init__(self, on_double_clap: Callable[[], None], on_error: Callable[[str], None],
                 device=None, **detector_kwargs) -> None:
        self._cb, self._err, self._device = on_double_clap, on_error, device
        self._det = ClapDetector(**detector_kwargs)
        self._stream = None
        self._buf: deque = deque()
        self._capturing = False
        self._capture_started = 0.0
        self._lock = threading.Lock()
        self.level = 0.0                 # latest rms, for --test-mic

    def start(self) -> bool:
        try:
            import sounddevice as sd
            self._stream = sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                blocksize=BLOCK, device=self._device, callback=self._audio)
            self._stream.start()
            return True
        except Exception as exc:  # no mic, no permission, no PortAudio
            self._err(f"{type(exc).__name__}: {exc}")
            return False

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _audio(self, indata, frames, time_info, status) -> None:
        mono = indata[:, 0]
        self.level = float(np.sqrt(np.mean(np.square(mono))))
        with self._lock:
            if self._capturing:
                self._buf.append(mono.copy())
                if time.monotonic() - self._capture_started > MAX_CAPTURE_S:
                    self._capturing = False
                return                    # no clap detection while recording
        if self._det.feed(mono, time.monotonic()):
            try:
                self._cb()
            except Exception:
                pass

    def start_capture(self) -> None:
        with self._lock:
            self._buf.clear()
            self._capturing = True
            self._capture_started = time.monotonic()

    def stop_capture(self) -> bytes:
        """Return the recorded clip as a 16 kHz mono WAV, or b'' if too short."""
        with self._lock:
            self._capturing = False
            chunks = list(self._buf)
            self._buf.clear()
        if not chunks:
            return b""
        pcm = np.clip(np.concatenate(chunks), -1.0, 1.0)
        if len(pcm) < SAMPLE_RATE * 0.3:
            return b""
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes((pcm * 32767).astype("<i2").tobytes())
        return out.getvalue()


def run_mic_test(sensitivity: float, device=None) -> None:
    """Terminal meter for tuning. Needs no Qt."""
    hits = []

    def show(msg: str) -> None:
        print("\r" + " " * 70 + "\r  " + msg)

    listener = ClapListener(lambda: hits.append(time.monotonic()), lambda m: print("mic error:", m),
                            device=device, sensitivity=sensitivity, trace=show)
    if not listener.start():
        return
    print("Mic test. Clap twice, then try a snap and some talking. Each loud sound shows\n"
          "why it was accepted or rejected. Ctrl+C to stop.\n")
    try:
        while True:
            bars = int(min(1.0, listener.level * 6) * 40)
            print(f"\r|{'#' * bars:<40}| {listener.level:0.3f}", end="", flush=True)
            if hits:
                hits.clear()
                print("\n  double clap detected\n")
            time.sleep(0.05)
    except KeyboardInterrupt:
        print()
    finally:
        listener.stop()


def profile_from_samples(samples: list) -> dict:
    """Turn measured claps into detector limits, with a safety margin on each side."""
    cen = [x["centroid"] for x in samples]
    flat = [x["flatness"] for x in samples]
    decay = [x["decay"] for x in samples]
    low = [x["low_frac"] for x in samples]
    return {
        "cen_min": round(max(200.0, 0.6 * min(cen)), 1),
        "cen_max": round(min(7500.0, 1.5 * max(cen)), 1),
        "flat_min": round(0.35 * min(flat), 3),
        "decay_min": round(max(2.0, 0.6 * min(decay)), 1),
        "low_max": round(min(0.9, max(0.15, 2.0 * max(low))), 2),
    }


def save_profile(profile: dict) -> str:
    import json
    from . import config
    try:
        data = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("claps", {})["profile"] = profile
    config.CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return str(config.CONFIG_PATH)


def run_calibration(sensitivity: float = 1.0, device=None, needed: int = 6) -> None:
    """Learn what a clap sounds like on this mic. Clap once, wait a second, repeat."""
    samples: list = []
    listener = ClapListener(lambda: None, lambda m: print("mic error:", m),
                            device=device, sensitivity=sensitivity,
                            trace=lambda m: print("  " + m) if m.startswith("heard") else None)
    listener._det.collector = samples.append
    if not listener.start():
        return
    print(f"Calibration. Clap ONCE, wait about a second, clap again. {needed} claps needed.")
    print("Stay quiet in between. No talking, no snapping. Ctrl+C to cancel.\n")
    try:
        deadline = time.monotonic() + 90
        while len(samples) < needed and time.monotonic() < deadline:
            time.sleep(0.1)
    except KeyboardInterrupt:
        print("\nCancelled, nothing saved.")
        listener.stop()
        return
    listener.stop()
    if len(samples) < needed:
        print(f"\nOnly heard {len(samples)} clean claps. Try again, a bit harder or closer to the mic.")
        return
    profile = profile_from_samples(samples)
    where = save_profile(profile)
    print(f"\nSaved to {where}")
    print("  " + "  ".join(f"{k} {v}" for k, v in profile.items()))
    print("Now run jarvis-cat and clap twice.")


if __name__ == "__main__":
    import sys
    from . import config
    cfg = config.load()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "test"
    if cmd == "calibrate":
        run_calibration(cfg["claps"]["sensitivity"], cfg["mic_device"])
    else:
        run_mic_test(cfg["claps"]["sensitivity"], cfg["mic_device"])
