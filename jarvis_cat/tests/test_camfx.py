"""Headless tests for the camera effects: parser, clock, snap detector, compositor.

Run with:  python -m unittest jarvis_cat.tests.test_camfx -v
No camera, mic, GUI or network is needed.
"""

from __future__ import annotations

import math
import unittest

import numpy as np

from jarvis_cat import camfx, vcam
from jarvis_cat.boxpen import BoxPen
from jarvis_cat import camfx_assets as assets
from jarvis_cat import camfx_triggers as tr
from jarvis_cat.snap import SnapDetector, SnapSignal, HandMotionGate
from jarvis_cat.vcam import FakeCam

assets.OFFLINE = True          # draw the plates, never touch the network in a test
RATE = 16000
BLOCK = 160

PHRASINGS = [
    ("hey jarvis if i snap i want u to put a ironman suit on me and like the thanos glove", "snap", "ironman_snap"),
    ("if i snap put me in the iron man suit then remove it", "snap", "ironman_snap"),
    ("for one minute if i snap put an ironman suit on me", "snap", "ironman_snap"),
    ("just one snap and put the iron man armour on me", "snap", "ironman_snap"),
    ("when i snap show me as iron man", "snap", "ironman_snap"),
    ("if i draw a box i want that box to be the bahamas", "box", "region_plate"),
    ("ima draw a box, make it the bahamas", "box", "region_plate"),
    ("if i draw a box on my camera make it tokyo", "box", "region_plate"),
    ("whenever i snap, give me the endgame gauntlet", "snap", "ironman_snap"),
    ("if i clap put a crown on me", "clap", "text"),
    ("for 30 seconds if i snap put the iron man suit on me", "snap", "ironman_snap"),
    ("hey jarvis when i snap make me look like iron man at endgame snapping his fingers just for one snap after that remove that", "snap", "ironman_snap"),
]

DUD = [
    "what's the weather tomorrow",
    "open youtube and play lofi",
    "if i sneeze put a hat on me",       # a trigger we do not have
    "",
]


def floor(seconds: float, amp: float = 0.006, seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(int(RATE * seconds)) * amp).astype(np.float32)


def crack(amp: float = 0.5, seconds: float = 0.022) -> np.ndarray:
    rng = np.random.default_rng(11)
    return (rng.standard_normal(int(RATE * seconds)) * amp).astype(np.float32)


def blocks(samples: np.ndarray):
    for i in range(0, len(samples) - BLOCK + 1, BLOCK):
        yield samples[i:i + BLOCK]


def run_detector(samples: np.ndarray, moving: bool = True):
    det, gate = SnapDetector(), HandMotionGate()
    now, hits = 0.0, []
    for i, block in enumerate(blocks(samples)):
        now = i * 0.01
        if moving:
            gate.feed(0.5 + 0.09 * math.sin(i / 2.0), 0.5 + 0.06 * math.cos(i / 3.0), now)
        snap = det.feed(block, now)
        if snap and gate.busy(now):
            hits.append(snap)
    return hits


def double_snap() -> np.ndarray:
    return np.concatenate([floor(0.45), crack(), floor(0.24), crack(), floor(0.35)])


class TestParser(unittest.TestCase):
    def test_twelve_phrasings_map(self):
        for text, trigger, action in PHRASINGS:
            rule = tr.parse_rule(text, now=0.0)
            self.assertIsNotNone(rule, text)
            self.assertEqual(rule.trigger, trigger, text)
            self.assertEqual(rule.action, action, text)

    def test_place_is_extracted(self):
        self.assertEqual(tr.parse_rule("if i draw a box, make it the bahamas", 0).subject, "The Bahamas")
        self.assertEqual(tr.parse_rule("if i draw a box on my camera make it tokyo", 0).subject, "Tokyo")

    def test_duds_do_not_parse(self):
        for text in DUD:
            self.assertIsNone(tr.parse_rule(text, 0.0), text)

    def test_durations(self):
        one_min = tr.parse_rule("for one minute if i snap put the suit on me", 0)
        self.assertEqual(one_min.seconds, 60.0)
        self.assertTrue(one_min.one_shot)
        thirty = tr.parse_rule("for 30 seconds if i snap put the suit on me", 0)
        self.assertEqual(thirty.seconds, 30.0)
        default = tr.parse_rule("if i snap put the suit on me", 0)
        self.assertEqual(default.seconds, 60.0)
        self.assertTrue(default.one_shot, "everything here is one-shot unless told otherwise")

    def test_remove_phrasing_forces_one_shot(self):
        rule = tr.parse_rule("if i snap put the suit on then remove it", 0)
        self.assertTrue(rule.one_shot)

    def test_stop_phrases(self):
        self.assertTrue(tr.is_stop("hey jarvis stop the snap thing"))
        self.assertTrue(tr.is_stop("cancel the camera effect"))
        self.assertFalse(tr.is_stop("if i snap put the suit on"))


class TestStore(unittest.TestCase):
    def test_expiry_drops_the_rule(self):
        store = tr.ArmStore()
        rule = store.arm(tr.parse_rule("for one minute if i snap put the suit on me", 0.0))
        self.assertEqual(len(store.live(1.0)), 1)
        store.tick(61.0)
        self.assertEqual(store.live(61.0), [])
        self.assertNotIn(rule.id, store.rules)

    def test_fire_is_one_shot_then_clean(self):
        store = tr.ArmStore()
        store.arm(tr.parse_rule("if i snap put the iron man suit on me", 0.0))
        fired = store.fire("snap", 2.0)
        self.assertIsNotNone(fired)
        self.assertTrue(store.burst(2.1))
        self.assertEqual(store.live(2.1), [], "one shot leaves nothing armed")
        self.assertEqual(store.burst(9.0), [], "the effect window closes on its own")
        self.assertIsNone(store.fire("snap", 9.0))

    def test_wrong_trigger_does_not_fire(self):
        store = tr.ArmStore()
        store.arm(tr.parse_rule("if i draw a box, make it the bahamas", 0.0))
        self.assertIsNone(store.fire("snap", 1.0))
        self.assertIsNotNone(store.fire("box", 1.0))

    def test_clear(self):
        store = tr.ArmStore()
        store.arm(tr.parse_rule("if i snap put the suit on me", 0.0))
        store.clear()
        self.assertEqual(store.live(), [])


class TestSnapDetector(unittest.TestCase):
    def test_double_snap_fires(self):
        hits = run_detector(double_snap())
        self.assertEqual(len(hits), 1, f"expected exactly one snap, got {len(hits)}")
        self.assertGreaterEqual(hits[0].confidence, 0.5)

    def test_single_crack_is_quiet(self):
        self.assertEqual(run_detector(np.concatenate([floor(0.45), crack(), floor(0.5)])), [])

    def test_silence_is_quiet(self):
        self.assertEqual(run_detector(floor(1.6)), [])

    def test_still_hand_blocks_it(self):
        self.assertEqual(run_detector(double_snap(), moving=False), [])

    def test_signal_requires_the_gate(self):
        signal, now = SnapSignal(), 0.0
        for i, block in enumerate(blocks(double_snap())):
            now = i * 0.01
            signal.feed(block, (0.5 + 0.09 * math.sin(i / 2.0), 0.5), now)
        self.assertTrue(signal.gate.busy(now))

    def test_cooldown(self):
        det = SnapDetector(cooldown=2.0)
        samples = np.concatenate([double_snap(), floor(0.15), crack(), floor(0.15), crack(), floor(0.3)])
        hits = [det.feed(b, i * 0.01) for i, b in enumerate(blocks(samples))]
        self.assertEqual(len([h for h in hits if h]), 1)


class TestGraph(unittest.TestCase):
    def setUp(self):
        self.graph = camfx.Graph()
        pts = {camfx.NOSE: (0.5, 0.32, 0.9), camfx.LS: (0.36, 0.42, 0.9), camfx.RS: (0.64, 0.42, 0.9),
               camfx.LE: (0.28, 0.58, 0.9), camfx.RE: (0.72, 0.58, 0.9),
               camfx.LW: (0.24, 0.72, 0.9), camfx.RW: (0.76, 0.72, 0.9)}
        self.ctx = camfx.Ctx(landmarks=pts, rule=tr.parse_rule("if i snap put the iron man suit on me", 0.0),
                             box=(300, 200, 900, 560))

    def test_shape_is_stable_over_sixty_frames(self):
        frame = np.zeros((720, 1280, 3), np.uint8)
        frame[:, :, 1] = 90
        for i in range(60):
            self.ctx.progress = i / 59.0
            self.ctx.now = i * 0.04
            out = self.graph.run(frame.copy(), self.ctx)
            self.assertEqual(out.shape, (720, 1280, 3), f"shape drift at frame {i}")
            self.assertEqual(out.dtype, np.uint8)
        self.assertEqual(self.graph.errors, [], f"passes raised: {self.graph.errors}")

    def test_graceful_with_no_landmarks(self):
        empty = camfx.Ctx(rule=self.ctx.rule, progress=0.5)
        out = self.graph.run(np.zeros((360, 640, 3), np.uint8), empty)
        self.assertEqual(out.shape, (360, 640, 3))

    def test_region_pass_writes_a_box(self):
        ctx = camfx.Ctx(rule=tr.parse_rule("if i draw a box, make it the bahamas", 0.0), progress=0.5,
                        box=(100, 80, 500, 360))
        frame = np.full((480, 640, 3), 20, np.uint8)
        out = self.graph.run(frame, ctx)
        self.assertGreater(int(out[200:240, 300:340].mean()), 25, "the plate was not pasted in")


class TestEngine(unittest.TestCase):
    def test_pass_through_then_effect_then_clean(self):
        engine = camfx.CamFX(cfg={"size": (640, 360), "preview": False})
        engine.vcam = FakeCam()
        frame = np.full((360, 640, 3), 60, np.uint8)
        clean = engine.render(frame.copy(), now=0.0)
        self.assertEqual(engine.vcam.sent, 0, "an idle frame is pushed raw, no graph work")
        self.assertTrue(np.array_equal(clean, frame))

        engine.store.arm(tr.parse_rule("if i snap put the iron man suit on me", 0.0))
        engine.fire("snap", 0.9, now=0.05)
        engine.render(frame.copy(), now=0.1)
        self.assertEqual(engine.vcam.sent, 1, "the effect frame goes to the virtual cam")
        engine.render(frame.copy(), now=5.0)
        self.assertEqual(engine.store.live(5.0), [], "the rule cleared itself")
        self.assertEqual(engine.store.burst(5.0), [], "the effect window ended")

    def test_service_ingest_arms_without_a_camera(self):
        from jarvis_cat import camfx_wire
        service = camfx_wire.CamFXService(engine=camfx.CamFX(cfg={"preview": False}))
        service.started = True
        handled, said = service.ingest("if i snap put the iron man suit on me for one minute")
        self.assertTrue(handled)
        self.assertIn("armed", said)
        self.assertEqual(len(service.engine.store.live()), 1)
        self.assertEqual(service.escape(), "camera effects cleared")
        self.assertEqual(service.engine.store.live(), [])

    def test_ingest_ignores_plain_sentences(self):
        from jarvis_cat import camfx_wire
        service = camfx_wire.CamFXService(engine=camfx.CamFX(cfg={"preview": False}))
        service.started = True
        self.assertFalse(service.ingest("open youtube")[0])
        self.assertFalse(service.ingest("if i sneeze put a hat on me")[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)


def _square(cx=0.5, cy=0.5, r=0.16, steps=8, t0=0.0, dt=0.02):
    """A closed box traced by a fingertip, corner to corner."""
    pts = []
    corners = [(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r)]
    t = t0
    for i in range(4):
        a, b = corners[i], corners[(i + 1) % 4]
        for s in range(steps):
            k = s / steps
            pts.append(((a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k), t))
            t += dt
    pts.append((corners[0][0], corners[0][1]))
    return pts, t


class TestBoxPen(unittest.TestCase):
    def setUp(self):
        self.pen = BoxPen()

    def test_a_traced_square_opens_a_box(self):
        pts, t = _square()
        out = None
        for point, stamp in pts:
            out = self.pen.feed(point, stamp)
            if out:
                break
        self.assertIsNotNone(out, "a full square did not register")
        x0, y0, x1, y1 = out
        self.assertAlmostEqual(x0, 0.34, places=1)
        self.assertAlmostEqual(y1, 0.66, places=1)

    def test_a_circle_is_not_a_box(self):
        pts, t = [], 0.0
        for i in range(90):
            ang = i * (2 * math.pi / 90)
            pts.append(((0.5 + 0.17 * math.cos(ang), 0.5 + 0.17 * math.sin(ang)), t))
            t += 0.02
        out = None
        for point, stamp in pts:
            out = self.pen.feed(point, stamp) or out
        self.assertIsNone(out, "a circle was accepted as a box")

    def test_a_jiggle_is_ignored(self):
        out = None
        for i in range(20):
            out = self.pen.feed((0.5 + 0.01 * (i % 2), 0.5), i * 0.02) or out
        self.assertIsNone(out)

    def test_a_swipe_is_ignored(self):
        out = None
        for i in range(40):
            out = self.pen.feed((0.2 + 0.016 * i, 0.5), i * 0.02) or out
        self.assertIsNone(out, "a straight line is not a box")

    def test_cooldown_swallows_the_second_box(self):
        pts, t = _square()
        for point, stamp in pts:
            if self.pen.feed(point, stamp):
                break
        again, _ = _square(t0=t + 0.2)
        self.assertIsNone(self.pen.feed((0.9, 0.1), t + 0.25), "cooldown did not hold")

    def test_a_lost_hand_drops_the_stroke(self):
        pts, t = _square(steps=4)
        for point, stamp in pts[:8]:
            self.pen.feed(point, stamp)
        self.assertTrue(self.pen.drawing)
        self.pen.feed(None, t + 3.0)
        self.assertFalse(self.pen.drawing)


class TestVcam(unittest.TestCase):
    def test_unitycapture_is_tried_first(self):
        self.assertEqual(vcam.BACKENDS[0], "unitycapture", "OBS must not be the first backend")

    def test_obs_is_only_a_fallback(self):
        self.assertIn("obs", vcam.BACKENDS)
        self.assertGreater(vcam.BACKENDS.index("obs"), 0)

    def test_driver_hint_points_at_the_installer(self):
        hint = vcam.driver_hint()
        self.assertIn("install-camfx.ps1", hint)
        self.assertIn(vcam.DEVICE_HINT, hint)

    def test_probe_never_raises_without_pyvirtualcam(self):
        ok, why = vcam.probe()
        self.assertIsInstance(ok, bool)
        self.assertIsInstance(why, str)


class TestDeliverBox(unittest.TestCase):
    def test_normalised_box_reaches_the_handoff_in_pixels(self):
        engine = camfx.CamFX(cfg={"size": (640, 360), "preview": False})
        seen = []
        engine.on_box = seen.append
        engine.deliver_box((0.25, 0.25, 0.75, 0.75))
        self.assertEqual(seen, [(160, 90, 480, 270)])
        self.assertEqual(engine.box, (160, 90, 480, 270))
