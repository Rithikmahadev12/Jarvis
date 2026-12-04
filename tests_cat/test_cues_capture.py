"""Cues and capture: no Qt, no screen, no network. Synthetic frames only."""

import threading
import time

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from jarvis_cat import capture, coach as coachmod, cues, widgetspec

RNG = np.random.default_rng(7)


def make_scene(w=1280, h=720, seed=1):
    rng = np.random.default_rng(seed)
    base = np.zeros((h, w, 3), np.uint8)
    base[:] = (40, 60, 50)
    noise = rng.integers(0, 25, (h, w, 3), dtype=np.uint8)
    return cv2.add(base, noise)


def stamp(frame, x, y, size=(90, 40)):
    """A made-up on-screen prompt: textured box with some text-like marks. Not any real game's UI."""
    out = frame.copy()
    w, h = size
    patch = np.full((h, w, 3), 230, np.uint8)
    cv2.rectangle(patch, (2, 2), (w - 3, h - 3), (20, 20, 20), 2)
    cv2.putText(patch, "OPEN", (8, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (10, 10, 200), 2)
    out[y:y + h, x:x + w] = patch
    return out


BOX = (800, 500, 890, 540)


def learn(frame, **kw):
    spec, msg = cues.learn_template(frame, BOX, label="thing", **kw)
    assert spec, msg
    return spec


# ------------------------------------------------------------------ normalize
def test_normalize_rejects_unknown_detector_and_junk():
    assert cues.normalize_cue(None) is None
    assert cues.normalize_cue({"detector": {"type": "exec", "cmd": "calc"}}) is None
    assert cues.normalize_cue({"detector": {"type": "template", "crop": "not base64!!", "ref_w": 100}}) is None
    assert cues.normalize_cue({"detector": {"type": "template", "crop": "AAAA", "ref_w": 0}}) is None


def test_normalize_clamps_and_drops_extra_keys():
    c = cues.normalize_cue({
        "label": "x" * 500, "evil": "rm -rf", "confirm_frames": 9999, "min_gap_s": -4, "fire_on": "explode",
        "detector": {"type": "region_change", "region": [-3, 2, 9, 9], "threshold": 50, "shell": "no"},
        "action": {"type": "shell", "cmd": "calc"},
    })
    assert c and len(c["label"]) == cues.MAX_LABEL and "evil" not in c
    assert c["confirm_frames"] == 30 and c["min_gap_s"] == 0 and c["fire_on"] == "appear"
    assert c["action"] == {"type": "counter", "target": "", "delta": 1}
    assert "shell" not in c["detector"] and c["detector"]["threshold"] == 0.9
    x, y, w, h = c["detector"]["region"]
    assert 0 <= x <= 1 and 0 <= y <= 1 and x + w <= 1.0001 and y + h <= 1.0001


def test_say_action_needs_text():
    assert cues.normalize_cue({"detector": {"type": "color"}, "action": {"type": "say"}}) is None
    ok = cues.normalize_cue({"detector": {"type": "color"}, "action": {"type": "say", "text": "storm"}})
    assert ok["action"]["text"] == "storm"


# ------------------------------------------------------------------ teaching
def test_learn_rejects_tiny_huge_and_plain():
    f = stamp(make_scene(), 800, 500)
    assert cues.learn_template(f, (10, 10, 20, 20))[0] is None
    assert cues.learn_template(f, (0, 0, 1000, 700))[0] is None
    flat = np.full((720, 1280, 3), 90, np.uint8)
    spec, msg = cues.learn_template(flat, (100, 100, 200, 150))
    assert spec is None and "plain" in msg


def test_learned_cue_fires_on_appear_and_counts_each_visit():
    bg = make_scene()
    spec = learn(stamp(bg, 800, 500))
    spec["min_gap_s"] = 0
    cs = cues.CueSet()
    assert cs.add(spec)
    shown, hidden = stamp(bg, 800, 500), bg
    fires, t = 0, 0.0
    for visit in range(3):
        for _ in range(6):
            t += 0.03
            fires += len(cs.on_frame(shown, t))
        for _ in range(6):
            t += 0.03
            fires += len(cs.on_frame(hidden, t))
    assert fires == 3


def test_noise_blip_does_not_fire_and_small_shift_still_matches():
    bg = make_scene()
    spec = learn(stamp(bg, 800, 500))
    spec["min_gap_s"] = 0
    cs = cues.CueSet()
    cs.add(spec)
    assert cs.on_frame(stamp(bg, 800, 500), 0.0) == []          # confirm_frames=2: one frame is not enough
    assert cs.on_frame(bg, 0.03) == []
    cs2 = cues.CueSet()
    cs2.add(spec)
    shifted = stamp(bg, 812, 506)                                # moved a little, inside the search area
    out = cs2.on_frame(shifted, 0.0) + cs2.on_frame(shifted, 0.03)
    assert len(out) == 1


def test_far_away_copy_ignored_unless_anywhere():
    bg = make_scene()
    near_spec = learn(stamp(bg, 800, 500))
    far = stamp(bg, 100, 100)
    for spec, expect in ((near_spec, 0), (learn(stamp(bg, 800, 500), anywhere=True), 1)):
        spec["min_gap_s"] = 0
        cs = cues.CueSet()
        cs.add(spec)
        got = len(cs.on_frame(far, 0.0)) + len(cs.on_frame(far, 0.03))
        assert got == expect


def test_template_rescales_when_frame_size_changes():
    bg = make_scene()
    spec = learn(stamp(bg, 800, 500))
    spec["min_gap_s"] = 0
    small = cv2.resize(stamp(bg, 800, 500), (960, 540), interpolation=cv2.INTER_AREA)
    cs = cues.CueSet()
    cs.add(spec)
    assert len(cs.on_frame(small, 0.0) + cs.on_frame(small, 0.03)) == 1


def test_min_gap_blocks_double_count():
    bg = make_scene()
    spec = learn(stamp(bg, 800, 500))
    spec["min_gap_s"] = 5
    cs = cues.CueSet()
    cs.add(spec)
    shown = stamp(bg, 800, 500)
    n, t = 0, 0.0
    for _ in range(3):
        for _ in range(4):
            t += 0.05
            n += len(cs.on_frame(shown, t))
        for _ in range(4):
            t += 0.05
            n += len(cs.on_frame(bg, t))
    assert n == 1


def test_fire_on_disappear():
    bg = make_scene()
    spec = learn(stamp(bg, 800, 500), fire_on="disappear")
    spec["min_gap_s"] = 0
    cs = cues.CueSet()
    cs.add(spec)
    shown = stamp(bg, 800, 500)
    fired = [bool(cs.on_frame(shown, i * 0.03)) for i in range(4)] + [bool(cs.on_frame(bg, 0.2 + i * 0.03)) for i in range(5)]
    assert fired.count(True) == 1 and fired.index(True) >= 4


def test_color_and_region_change_detectors():
    bg = make_scene()
    red = bg.copy()
    red[100:200, 100:300] = (0, 0, 255)
    color = {"label": "red", "detector": {"type": "color", "region": [0.05, 0.1, 0.3, 0.2], "hsv_low": [0, 150, 150],
                                          "hsv_high": [10, 255, 255], "min_fraction": 0.3}, "min_gap_s": 0}
    cs = cues.CueSet()
    assert cs.add(color)
    assert cs.on_frame(bg, 0.0) == [] and len(cs.on_frame(red, 0.03) + cs.on_frame(red, 0.06)) == 1
    flash = {"label": "flash", "detector": {"type": "region_change", "region": [0, 0, 1, 1], "threshold": 0.2},
             "action": {"type": "say", "text": "flash"}, "confirm_frames": 1, "min_gap_s": 0}
    cs2 = cues.CueSet()
    cs2.add(flash)
    white = np.full_like(bg, 255)
    assert cs2.on_frame(bg, 0.0) == []
    ev = cs2.on_frame(white, 0.03)
    assert ev and ev[0].action["type"] == "say"


def test_remove_by_label_and_store_roundtrip(tmp_path):
    bg = make_scene()
    spec = learn(stamp(bg, 800, 500))
    cs = cues.CueSet()
    cs.add(spec)
    store = cues.CueStore(tmp_path / "cues.json")
    store.save(cs.specs())
    back = cues.CueSet()
    for s in store.load():
        assert back.add(s)
    assert len(back) == 1 and back.remove("thing") == 1 and len(back) == 0
    (tmp_path / "cues.json").write_text("{not json")
    assert store.load() == []


# ------------------------------------------------------------------ voice commands
@pytest.mark.parametrize("text,expect", [
    ("learn it", ("learn", "", False)),
    ("Hey Jarvis, learn this", ("learn", "", False)),
    ("learn it as a chest", ("learn", "chest", False)),
    ("count it automatically", ("learn", "", False)),
    ("auto count the chest", ("learn", "chest", False)),
    ("that's the cue", ("learn", "", False)),
    ("learn what a chest looks like", ("learn", "chest", False)),
    ("learn it, it moves", ("learn", "", True)),
    ("forget the chest cue", ("forget", "chest")),
    ("forget all cues", ("forget", "all")),
    ("stop auto counting", ("forget", "all")),
    ("stop watching for chests", ("forget", "chests")),
    ("what are you watching for", ("list",)),
])
def test_cue_commands(text, expect):
    assert cues.parse_cue_command(text) == expect


@pytest.mark.parametrize("text", [
    "show me a counter for every chest i open", "plus one", "close the chest counter", "be my fortnite coach",
    "stop coaching", "coach, where should i land", "what's the weather", "that's cool", "learn python",
    "remember to call mom", "stop the music",
])
def test_cue_parser_leaves_other_requests_alone(text):
    assert cues.parse_cue_command(text) is None


def test_existing_parsers_still_own_their_phrases():
    assert widgetspec.parse_widget_request("show me a counter for every chest i open")["kind"] == "counter"
    assert coachmod.parse_coach_command("be my fortnite coach for this game")[0] == "start"


# ------------------------------------------------------------------ governor
def test_governor_drops_to_what_the_machine_can_hold():
    g = capture.FpsGovernor(ceiling=60, floor=5)
    for _ in range(60):
        g.update(busy_s=0.04, dt_s=0.04, moved=True)          # 40 ms of work per frame
    assert 18 <= g.target <= 21                               # 0.8 / 0.04 = 20 fps


def test_governor_stays_at_ceiling_when_cheap_and_never_below_floor():
    g = capture.FpsGovernor(ceiling=60, floor=5)
    for _ in range(40):
        g.update(0.003, 0.0167, True)
    assert g.target == pytest.approx(60, abs=0.01)
    slow = capture.FpsGovernor(ceiling=60, floor=5)
    for _ in range(80):
        slow.update(2.0, 2.0, True)
    assert slow.target == 5


def test_governor_idles_when_still_and_snaps_back_up_gently():
    g = capture.FpsGovernor(ceiling=60, floor=5, idle_fps=12, idle_after_s=4)
    for _ in range(400):
        g.update(0.003, 0.02, False)                          # 8 seconds of nothing moving
    assert g.target == 12
    g.update(0.003, 0.02, True)
    first = g.target
    for _ in range(30):
        g.update(0.003, 0.02, True)
    assert first < 30 and g.target == pytest.approx(60, abs=0.01)


def test_governor_backs_off_when_over_cpu_budget():
    g = capture.FpsGovernor(ceiling=60, floor=5, cpu_budget_cores=1.0)
    for _ in range(10):
        g.update(0.003, 0.0167, True, cpu_cores=2.0)
    assert g.target < 40


# ------------------------------------------------------------------ engine with a fake screen
class FakeBackend:
    name = "fake"

    def __init__(self, frames, none_every=0):
        self.frames, self.i, self.none_every, self.closed = frames, 0, none_every, False

    def grab(self, rect):
        self.i += 1
        if self.none_every and self.i % self.none_every == 0:
            return None
        return self.frames[self.i % len(self.frames)]

    def close(self):
        self.closed = True


def fake_engine(backend, **cfg):
    t = capture.Target(capture.Rect(0, 0, 1280, 720), "fake game", 0)
    return capture.CaptureEngine({"ceiling_fps": 120, **cfg}, backend_factory=lambda: backend, resolver=lambda hints, pid: t)


def test_engine_publishes_frames_to_subscribers_and_stops_clean():
    frames = [make_scene(seed=i) for i in range(3)]
    be = FakeBackend(frames, none_every=5)
    eng = fake_engine(be)
    got, lock = [], threading.Lock()

    def sub(f):
        with lock:
            got.append(f)

    eng.subscribe(sub)
    eng.hold("a")
    time.sleep(0.8)
    eng.release("a")
    assert not eng.running() and be.closed
    assert len(got) > 20, f"only {len(got)} frames in 0.8 s"
    assert eng.stats["backend"] == "fake" and eng.stats["frames"] == len(got)
    assert any(not f.moved for f in got) and any(f.moved for f in got)      # unchanged-screen frames are reported
    assert all(f.bgr.shape[1] <= 1280 for f in got)
    seqs = [f.seq for f in got]
    assert seqs == sorted(seqs)


def test_engine_downscales_big_sources_and_keeps_ring():
    big = [np.zeros((1080, 1920, 3), np.uint8) + 30]
    eng = fake_engine(FakeBackend(big), analysis_width=960, ceiling_fps=100)
    eng.hold("a")
    time.sleep(0.9)
    f = eng.latest()
    ring = eng.recent(5)
    eng.release("a")
    assert f.bgr.shape[:2] == (540, 960) and f.source_size == (1920, 1080)
    assert 2 <= len(ring) <= 7


def test_engine_holders_refcount_and_bad_subscriber_is_survivable():
    eng = fake_engine(FakeBackend([make_scene()]))

    def boom(_f):
        raise ValueError("bad subscriber")

    eng.subscribe(boom)
    eng.hold("coach")
    eng.hold("cues")
    time.sleep(0.2)
    eng.release("coach")
    assert eng.running()
    assert eng.stats["frames"] > 0 and "bad subscriber" in eng.stats["error"]
    eng.release("cues")
    assert not eng.running()


def test_engine_heavy_subscriber_lowers_fps_instead_of_freezing():
    eng = fake_engine(FakeBackend([make_scene()]), ceiling_fps=120)
    eng.subscribe(lambda f: time.sleep(0.03))                  # an analysis step that costs 30 ms
    eng.hold("a")
    time.sleep(1.6)
    target = eng.stats["target_fps"]
    eng.release("a")
    assert 10 <= target <= 30


def test_auto_backend_falls_back_when_first_fails():
    class Bad:
        name = "bad"

        def __init__(self):
            raise OSError("no gpu")

    class Good:
        name = "good"

        def grab(self, rect):
            return np.zeros((100, 200, 3), np.uint8)

        def close(self):
            pass

    ab = capture.AutoBackend([Bad, Good])
    frame = ab.grab(capture.Rect(0, 0, 200, 100))
    assert frame.shape == (100, 200, 3) and ab.name == "good" and "bad" in ab.last_error
    with pytest.raises(RuntimeError):
        capture.AutoBackend([Bad]).grab(capture.Rect(0, 0, 200, 100))


def test_png_encoder_shrinks_and_roundtrips():
    import base64
    b64 = capture.to_png_b64(make_scene(1920, 1080), max_w=640)
    img = cv2.imdecode(np.frombuffer(base64.b64decode(b64), np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[1] == 640 and img.shape[0] == 360
