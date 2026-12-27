"""Headless checks for the camera effects: schema, playback, caps, triggers, geometry.

The sandbox has no camera, no opencv and no PySide6, so everything here runs on
numpy and synthetic frames. Run from the repo root:
    python -m pytest tests_cat/test_camfx.py -q      (or: python tests_cat/test_camfx.py)
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis_cat.camfx import camera, generate, imgutil, masks, particles, schema, session, shaders, vcam  # noqa: E402
from jarvis_cat.camfx.effect import Effect  # noqa: E402
from jarvis_cat.camfx.engine import Engine  # noqa: E402
from jarvis_cat.camfx.session import Session  # noqa: E402

EFFECTS = ROOT / "effects"
BUILTINS = ["endgame_snap", "glitch_teleport", "vhs_horror", "dust_blow", "balloon_float", "thermal_hunt"]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def add(self, s):
        self.t += s


def test_every_builtin_loads():
    for name in BUILTINS:
        spec = schema.load(EFFECTS / name)
        assert spec.duration > 0 and spec.layers
        assert not [p for p in spec.problems if "not found" in p], spec.problems


def test_bad_specs_are_rejected_readably():
    for raw, needle in (({"name": "x"}, "duration"),
                        ({"name": "x", "duration": 1, "layers": []}, "no layers"),
                        ({"duration": 1, "layers": [{"type": "flash"}]}, "name")):
        try:
            schema.parse(raw)
        except schema.SpecError as exc:
            assert needle in str(exc)
        else:
            raise AssertionError(f"{raw} was accepted")


def test_unknown_layer_and_missing_asset_are_skipped():
    spec = schema.parse({"name": "x", "duration": 1.0, "layers": [
        {"type": "hologram"}, {"type": "image", "asset": "art/nope.png"},
        {"type": "flash", "at": [0, 1]}]})
    assert len(spec.layers) == 1 and len(spec.problems) == 2


def test_track_interpolates_and_clamps():
    layer = schema.Layer("flash", 1.0, 2.0, {"strength": [0.0, 1.0]})
    assert abs(layer.at(1.0, "strength") - 0.0) < 1e-6
    assert abs(layer.at(2.0, "strength") - 1.0) < 1e-6
    assert abs(layer.at(1.5, "strength") - 0.5) < 0.06
    assert abs(layer.at(9.0, "strength") - 1.0) < 1e-6


def test_particles_stay_under_the_cap():
    field = particles.ParticleField(320, 180)
    field.add("dust", 1, (160, 170))
    for _ in range(400):
        field.step(0.1, 4000, (160, 170), 80)
    assert field.count <= particles.CAP


def test_synthetic_frame_through_every_effect():
    size = (320, 180)
    frame = camera.make_frame(size, 3)
    for name in BUILTINS:
        spec = schema.load(EFFECTS / name)
        eff = Effect(spec, size, 1)
        eff.problems = []
        person = np.ones((size[1], size[0]), np.float32) * 0.5
        for t in np.linspace(0, spec.duration, 6):
            out = eff.render(frame, float(t), 0.033, {"person": person, "hand": person * 0.4})
            assert out.shape == (size[1], size[0], 3) and out.dtype == np.uint8
        assert not eff.problems, (name, eff.problems)


def test_removal_ends_with_the_person_gone():
    size = (256, 144)
    frame = camera.make_frame(size, 0)
    spec = schema.load(EFFECTS / "dust_blow")
    eff = Effect(spec, size, 2)
    eff.problems = []
    person = np.ones((size[1], size[0]), np.float32)
    out = eff.render(frame, spec.duration, 0.033, {"person": person, "hand": person * 0.2})
    assert eff.remove is not None and eff.remove.mean() > 0.9
    assert out is not None


def test_shaders_change_pixels_and_keep_shape():
    frame = camera.make_frame((320, 180), 1)
    for name in shaders.REGISTRY:
        out = shaders.apply(name, frame, 0.8)
        assert out.shape == frame.shape and out.dtype == np.uint8
    assert abs(int(shaders.invert(frame, 1.0).astype(int).sum()) - int(frame.astype(int).sum())) > 0


def test_resize_and_blur_keep_geometry():
    frame = camera.make_frame((320, 180), 0)
    assert imgutil.resize(frame, (160, 90)).shape == (90, 160, 3)
    assert imgutil.resize(frame, (640, 360)).shape == (360, 640, 3)
    assert imgutil.box_blur(frame, 4).shape == frame.shape
    assert 0.0 <= imgutil.chroma_key(np.full((4, 4, 3), 255, np.uint8), (255, 0, 255)).min() <= 1.0


def test_session_counts_snaps_and_stops():
    clock = Clock()
    sink = vcam.FakeSink(64, 36)
    engine = Engine((64, 36), sink)
    engine.route = "live"
    ses = Session(engine, ROOT, clock=clock)
    states = []
    ses.on_state = lambda st, **k: states.append(st)
    assert ses.start("endgame_snap", uses=2)
    ses.armed()
    assert ses.snap() and ses.snap()
    assert not ses.snap()                     # budget spent while both runs still open
    clock.add(99)
    ses.tick()
    assert ses.state == session.OFF
    assert ses.used == 0
    for frame in (camera.make_frame((64, 36), i) for i in range(3)):
        engine.frame(frame)
    assert sink.frames >= 3


def test_second_snap_waits_for_the_first_to_finish():
    clock = Clock()
    ses = Session(Engine((64, 36), vcam.FakeSink(64, 36)), ROOT, clock=clock)
    ses.start("glitch_teleport", uses=2)
    ses.armed()
    assert ses.snap()
    clock.add(0.2)
    ses.tick()
    assert ses.state == session.RUNNING
    clock.add(5.0)                             # past duration + hold
    ses.tick()
    assert ses.state == session.LIVE and ses.used == 1


def test_preview_effect_does_not_reach_the_camera_sink():
    clock = Clock()
    sink = vcam.FakeSink(64, 36)
    engine = Engine((64, 36), sink)
    ses = Session(engine, ROOT, clock=clock)
    ses.start(None, uses=1)
    ses.armed()
    before = sink.frames
    ef = schema.load(EFFECTS / "vhs_horror")
    assert ses.preview(ef)
    engine.frame(camera.make_frame((64, 36), 0))
    assert sink.frames == before + 1          # the call keeps getting video...
    assert np.array_equal(sink.last, camera.make_frame((64, 36), 0))  # ...without the effect
    assert ses.go_live()
    engine.frame(camera.make_frame((64, 36), 1))
    assert sink.frames > before
    ses.stop()
    assert ses.state == session.OFF and engine.effect is None


def test_stop_is_instant_from_any_state():
    ses = Session(Engine((64, 36), vcam.FakeSink(64, 36)), ROOT)
    ses.start("thermal_hunt")
    ses.armed()
    ses.snap()
    ses.stop("stop camera effects")
    assert ses.state == session.OFF and ses.engine.effect is None
    assert ses.engine.route == "live"        # plain camera carries on, it just stops hiding the effect


def test_plate_capture_feeds_the_mask():
    engine = Engine((64, 36), vcam.FakeSink(64, 36))
    engine.capture_plate(3)
    for i in range(4):
        engine.frame(camera.make_frame((64, 36), 0))
    assert engine.mask.plate is not None
    person = engine.mask.compute(camera.make_frame((64, 36), 0))
    assert person.shape == (36, 64) and person.max() <= 1.0


def test_fake_vcam_receives_the_right_geometry():
    sink = vcam.FakeSink(320, 180)
    frame = camera.make_frame((320, 180), 0)
    assert sink.open() and sink.send(frame) and sink.frames == 1
    assert sink.last.shape == (180, 320, 3)
    sink.close()
    assert sink.closed


def test_generated_spec_from_a_mock_brain_renders():
    answer = json.dumps({"name": "blue_melt", "title": "Blue melt", "duration": 1.6, "end_state": "restore",
                         "layers": [{"type": "mask", "mode": "remove", "amount": [0, 1], "at": [0, 1]},
                                    {"type": "particles", "emitter": "bubble", "origin": "center", "at": [0, 1.2]},
                                    {"type": "shader", "name": "ripple", "strength": [0.1, 0.7], "at": [0, 0.8]}]})
    out = generate.create("melt in blue", ROOT / "home" / "scratch" / "genfx",
                          ask=lambda _p: f"```json\n{answer}\n```")
    assert out["ok"] and out["spec"].name == "blue_melt"
    eff = Effect(out["spec"], (160, 90), 1)
    eff.problems = []
    frame = camera.make_frame((160, 90), 0)
    out_frame = eff.render(frame, 0.8, 0.033, {"person": np.ones((90, 160), np.float32)})
    assert out_frame.shape == (90, 160, 3) and not eff.problems


def test_generation_falls_back_without_a_brain():
    out = generate.create("crumble into dust", ROOT / "home" / "scratch" / "genfx2")
    assert out["ok"] and out["note"] and out["spec"].layers


def test_frame_budget_at_720p():
    frame = camera.make_frame((1280, 720), 0)
    spec = schema.load(EFFECTS / "endgame_snap")
    eff = Effect(spec, (1280, 720), 3)
    eff.problems = []
    person = np.ones((720, 1280), np.float32) * 0.7
    times = []
    for t in (0.2, 1.0, 2.0, 3.0):
        started = time.perf_counter()
        eff.render(frame, t, 0.033, {"person": person, "hand": person * 0.3})
        times.append(time.perf_counter() - started)
    assert sum(times) / len(times) < 0.20, f"mean {sum(times) / len(times):.3f}s"


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in tests:
        try:
            fn()
            print(f"ok   {fn.__name__}")
        except Exception as exc:
            failed += 1
            print(f"FAIL {fn.__name__}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
