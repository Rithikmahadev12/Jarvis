"""Offline "hey jarvis" detection. Audio never leaves the machine.

Model loading is the fragile half. openwakeword lists models by name through its
own registry, and a packaged copy (or a fresh install with no download) does not
always resolve that name — which is how "hey jarvis" ended up silently off in the
exe. So a bundled model *file* is tried first, by path, then the plain name, and
when nothing loads the exact exception is kept in `error` and printed. Never a
silent off.
"""

from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

CHUNK = 1280  # 80 ms at 16 kHz, the size openwakeword expects

# Tried in order: the release model first, then the old short name.
MODELS = ("hey_jarvis_v0.1", "hey_jarvis")
FRAMEWORK = "onnx"


def model_dir():
    """Where openwakeword keeps its models — inside the package, bundled or installed."""
    try:
        import openwakeword
    except Exception:
        return None
    return Path(openwakeword.__file__).resolve().parent / "resources" / "models"


def candidates() -> list:
    """Model arguments to try, in order: a bundled file by path, then the name.

    A path is tried before a name because Model(name) resolves the name through
    openwakeword's registry, and a packaged copy may not carry that entry.
    """
    out: list = []
    d = model_dir()
    if d is not None:
        for stem in MODELS:
            for ext in (".onnx", ".tflite"):
                p = d / (stem + ext)
                if p.exists() and str(p) not in out:
                    out.append(str(p))
    out.extend(m for m in MODELS if m not in out)
    return out


class WakeWord:
    def __init__(self, on_wake: Callable[[], None], threshold: float = 0.5,
                 verbose: bool = True) -> None:
        self.on_wake, self.threshold, self.verbose = on_wake, float(threshold), verbose
        self._q: queue.Queue = queue.Queue(maxsize=400)
        self._model = None
        self.name = ""           # what loaded: a file path or a name
        self.error = ""          # why it did not, when start() returned False
        self.score = 0.0         # the last chunk's score, for --test-wake
        self.peak = 0.0          # the highest score since peak_reset()
        self.hits = 0

    def _load(self):
        """(Model, what built it, failures so far). Never raises past the caller."""
        from openwakeword.model import Model
        tried: list = []
        for arg in candidates():
            try:
                return Model(wakeword_models=[arg], inference_framework=FRAMEWORK), arg, tried
            except Exception as exc:
                tried.append(f"{Path(arg).name}: {type(exc).__name__}: {exc}")
        return None, "", tried

    def start(self) -> bool:
        tried: list = []
        try:
            model, name, tried = self._load()
        except Exception as exc:                 # openwakeword missing, no onnxruntime, ...
            model, name = None, ""
            tried = [f"import: {type(exc).__name__}: {exc}"]
        if model is None:
            try:                                 # a source run can still fetch it once
                from openwakeword import utils
                utils.download_models(["hey_jarvis_v0.1"])
                model, name, more = self._load()
                tried += more
            except Exception as exc:
                tried.append(f"download: {type(exc).__name__}: {exc}")
        if model is None:
            self.error = "; ".join(tried) or "no model found"
            if self.verbose:
                print(f"  wake    : off ({self.error})")
            return False
        self._model, self.name = model, name
        if self.verbose:
            label = Path(name).name or name
            print(f"  wake    : model {label}  threshold {self.threshold}")
            print('  wake    : say "hey jarvis"')
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def feed(self, block: np.ndarray) -> None:
        """Called from the audio thread, so it only queues."""
        try:
            self._q.put_nowait(block)
        except queue.Full:
            pass

    def peak_reset(self) -> None:
        self.peak = 0.0

    def _run(self) -> None:
        buf = np.zeros(0, dtype="float32")
        quiet_until = 0.0
        while True:
            buf = np.concatenate([buf, self._q.get()])
            while len(buf) >= CHUNK:
                chunk, buf = buf[:CHUNK], buf[CHUNK:]
                pcm = (np.clip(chunk, -1.0, 1.0) * 32767).astype(np.int16)
                try:
                    score = max(self._model.predict(pcm).values(), default=0.0)
                except Exception as exc:         # one bad chunk must not end the thread
                    if self.verbose:
                        print(f"  wake    : predict failed ({type(exc).__name__}: {exc})")
                    continue
                self.score = float(score)
                self.peak = max(self.peak, self.score)
                if score >= self.threshold and time.monotonic() >= quiet_until:
                    quiet_until = time.monotonic() + 2.5
                    self.hits += 1
                    if self.verbose:
                        print(f"  wake    : HEARD ({self.score:.2f} >= {self.threshold:.2f})")
                    try:
                        self._model.reset()
                    except Exception:
                        pass
                    self.on_wake()


def run_wake_test(threshold: float = 0.5, device=None) -> int:  # pragma: no cover - needs a mic
    """Live mic meter: the running score once a second, until Ctrl+C."""
    try:
        import sounddevice as sd
    except Exception as exc:
        print(f"  wake    : no sounddevice ({type(exc).__name__}: {exc})")
        return 1

    w = WakeWord(lambda: None, threshold)
    if not w.start():
        return 1

    state = {"last": time.monotonic()}

    def cb(indata, frames, tinfo, status) -> None:
        w.feed(indata[:, 0].astype("float32"))
        now = time.monotonic()
        if now - state["last"] >= 1.0:
            state["last"] = now
            mark = "  <-- over" if w.peak >= threshold else ""
            print(f"  wake    : score {w.score:.2f}  peak {w.peak:.2f}  hits {w.hits}{mark}")
            w.peak_reset()

    print('  wake    : say "hey jarvis" — Ctrl+C to stop')
    try:
        with sd.InputStream(channels=1, samplerate=16000, blocksize=CHUNK,
                            dtype="float32", device=device, callback=cb):
            while True:
                time.sleep(0.4)
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print(f"  wake    : mic failed ({type(exc).__name__}: {exc})")
        return 1
