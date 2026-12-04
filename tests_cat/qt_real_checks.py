"""Runs against REAL PySide6 (offscreen). Launched by test_qt_real.py in its own process, because the other
controller tests replace PySide6 with a stub in-process. Exits non-zero with a message on the first failure."""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import cv2
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from jarvis_cat import capture, cues, cuepicker, senses

app = QApplication.instance() or QApplication([])


def scene(seed=1, w=1280, h=720):
    rng = np.random.default_rng(seed)
    base = np.zeros((h, w, 3), np.uint8)
    base[:] = (40, 60, 50)
    return cv2.add(base, rng.integers(0, 25, (h, w, 3), dtype=np.uint8))


def stamp(frame, x=800, y=500):
    out = frame.copy()
    patch = np.full((40, 90, 3), 230, np.uint8)
    cv2.rectangle(patch, (2, 2), (87, 37), (20, 20, 20), 2)
    cv2.putText(patch, "OPEN", (8, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (10, 10, 200), 2)
    out[y:y + 40, x:x + 90] = patch
    return out


def check(cond, msg):
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)


def pump(seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


# ------------------------------------------------------------------ picker: stepping and dragging
bg = scene()
frames = [capture.Frame(i, 100.0 + i * 0.25, stamp(bg) if i < 3 else bg, capture.thumb_of(bg), True, 0.0, (1280, 720))
          for i in range(8)]
got = {}
pk = cuepicker.CuePicker(frames, QRect(0, 0, 1000, 600), "test")
pk.picked.connect(lambda f, b: got.update(frame=f, box=b))
pk.show()
pump(0.1)
check(pk.idx == 7, "picker should open on the newest frame")
for _ in range(5):
    QTest.keyClick(pk, Qt.Key.Key_Left)
check(pk.idx == 2, f"left x5 should land on frame 3, got index {pk.idx}")
QTest.keyClick(pk, Qt.Key.Key_Right)
QTest.keyClick(pk, Qt.Key.Key_Left)
ox, oy, s = pk._fit()
p0 = QPoint(int(ox + 800 * s), int(oy + 500 * s))
p1 = QPoint(int(ox + 890 * s), int(oy + 540 * s))
QTest.mousePress(pk, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p0)
QTest.mouseMove(pk, p1)
QTest.mouseRelease(pk, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p1)
pump(0.1)
check("box" in got, "dragging should emit picked")
x0, y0, x1, y1 = got["box"]
check(abs(x0 - 800) <= 3 and abs(y0 - 500) <= 3 and abs(x1 - 890) <= 3 and abs(y1 - 540) <= 3, f"box off: {got['box']}")
spec, msg = cues.learn_template(got["frame"], got["box"], label="thing")
check(spec is not None, f"the dragged box should teach a cue: {msg}")

cancelled = []
pk2 = cuepicker.CuePicker(frames, QRect(0, 0, 1000, 600))
pk2.cancelled.connect(lambda: cancelled.append(1))
pk2.show()
QTest.keyClick(pk2, Qt.Key.Key_Escape)
pump(0.05)
check(cancelled == [1], "Esc should cancel")

# ------------------------------------------------------------------ senses end to end with a fake screen
class FakeCounter:
    def __init__(self, title):
        self.spec = {"title": title}


class FakeOverlays:
    def __init__(self):
        self.counters, self.bumps, self.alive = [], [], True

    def find(self, hint="", kinds=None):
        return [c for c in self.counters if self.alive and (not hint or hint.lower() in c.spec["title"].lower())]

    def spawn(self, spec, announce=True):
        self.counters.append(FakeCounter(spec["title"]))
        return "w1"

    def bump(self, hint, delta):
        if not self.alive:
            return False, "gone"
        self.bumps.append((hint, delta))
        return True, "ok"


class Toggling:
    name = "fake"

    def __init__(self):
        self.i = 0
        self.a, self.b = bg, stamp(bg)

    def grab(self, rect):
        self.i += 1
        return self.b if (self.i // 15) % 2 else self.a

    def close(self):
        pass


import tempfile, pathlib
tmp = pathlib.Path(tempfile.mkdtemp())
tgt = capture.Target(capture.Rect(0, 0, 1280, 720), "fake", 0)
eng = capture.CaptureEngine({"ceiling_fps": 60}, backend_factory=Toggling, resolver=lambda h, p: tgt)
ov = FakeOverlays()
ov.counters.append(FakeCounter("Chests opened"))
said = []
sn = senses.Senses({"capture": {"hotkeys": False}}, ov, eng, cues.CueStore(tmp / "cues.json"))
sn.say.connect(said.append)

sn._pending = ("chest", False)
sn._on_picked(bg_with := stamp(bg), (800, 500, 890, 540))
check(len(sn.cues) == 1, f"cue should be learned, said: {said}")
check(eng.running(), "capture should run while a cue exists")
cue = next(iter(sn.cues.cues.values()))
check(cue.spec["action"]["target"] == "Chests opened", "cue should feed the existing counter")
cue.spec["min_gap_s"] = 0
pump(2.6)
n = len(ov.bumps)
check(n >= 3, f"counter should tick when the cue appears, got {n} (fps {eng.stats['fps']}, err {eng.stats['error']})")
check(all(b == ("Chests opened", 1) for b in ov.bumps), "every bump should be +1 on the learned counter")
print(f"  ticks={n} fps={eng.stats['fps']} backend={eng.stats['backend']}")

# closing the counter with its X stops the cue and lets capture go
ov.alive = False
pump(1.2)
check(len(sn.cues) == 0 and any("stopped watching" in s for s in said), f"cue should be dropped when the counter is closed: {said}")
check(not eng.running(), "capture should stop when nothing needs it")
check(cues.CueStore(tmp / "cues.json").load() == [], "removed cue should be gone from disk")

# restore from disk starts capture again
ov2 = FakeOverlays()
ov2.counters.append(FakeCounter("Chests opened"))
eng2 = capture.CaptureEngine({"ceiling_fps": 60}, backend_factory=Toggling, resolver=lambda h, p: tgt)
sn2 = senses.Senses({"capture": {"hotkeys": False}}, ov2, eng2, cues.CueStore(tmp / "cues2.json"))
sn2._pending = ("", False)
sn2._on_picked(stamp(bg), (800, 500, 890, 540))
sn2.shutdown()
sn3 = senses.Senses({"capture": {"hotkeys": False}}, ov2, capture.CaptureEngine({"ceiling_fps": 60}, backend_factory=Toggling,
                    resolver=lambda h, p: tgt), cues.CueStore(tmp / "cues2.json"))
check(sn3.restore() == 1 and sn3.engine.running(), "restore should reload the taught cue and restart capture")
sn3.shutdown()

# learning with nothing running arms capture and asks to say it again
eng4 = capture.CaptureEngine({"ceiling_fps": 60}, backend_factory=Toggling, resolver=lambda h, p: tgt)
sn4 = senses.Senses({"capture": {"hotkeys": False}}, FakeOverlays(), eng4, cues.CueStore(tmp / "cues4.json"))
msg = sn4.handle(("learn", "", False))
check("watching your game now" in msg and eng4.running(), f"arming message wrong: {msg}")
sn4.shutdown()
print("QT REAL CHECKS OK")
