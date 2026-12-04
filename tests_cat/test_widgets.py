"""Overlay widget specs and the game coach: parsing, safety, and controller routing. No display needed."""
import sys
import time

from tests_cat import qtstub
qtstub.install()

from jarvis_cat import widgetspec as W   # noqa: E402
from jarvis_cat import coach as CO       # noqa: E402


def kt(text):
    s = W.parse_widget_request(text)
    return (s["kind"], s["title"]) if s else None


def test_the_fortnite_chest_request_becomes_a_counter():
    assert kt("show me a counter for every chest i open") == ("counter", "Chests opened")
    assert kt("hey jarvis can you show me a counter on every chest i open this game") == ("counter", "Chests opened")
    assert kt("count every chest i open") == ("counter", "Chests opened")
    assert kt("keep track of my kills") == ("counter", "Kills")
    assert kt("bring up a kills counter") == ("counter", "Kills")


def test_hotkey_and_goal_are_read_from_the_sentence():
    s = W.parse_widget_request("show me a counter for every chest i open on f8")
    assert s["hotkey"] == "f8" and s["title"] == "Chests opened"
    s = W.parse_widget_request("make a counter for eliminations up to 10")
    assert s["goal"] == 10 and s["title"] == "Eliminations"


def test_timers_stopwatch_checklist_note():
    assert W.parse_widget_request("start a 5 minute timer")["seconds"] == 300
    assert W.parse_widget_request("set a timer for 90 seconds")["seconds"] == 90
    s = W.parse_widget_request("make a storm timer for 2 minutes 30 seconds")
    assert s["seconds"] == 150 and s["title"] == "Storm timer"
    assert W.parse_widget_request("start a stopwatch")["kind"] == "stopwatch"
    assert W.parse_widget_request("make a checklist for land at tilted, loot up, rotate")["items"] == \
        ["land at tilted", "loot up", "rotate"]
    assert W.parse_widget_request("pin a note saying rotate before storm 3")["text"] == "Rotate before storm 3"


def test_ordinary_requests_are_not_widgets():
    for t in ("show me pictures of a pangolin", "open youtube", "what's the weather", "play lofi on youtube",
              "set a reminder to drink water", "track my package"):
        assert W.parse_widget_request(t) is None, t


def test_unreadable_widget_requests_go_to_the_server():
    assert W.parse_widget_request("make me a scoreboard with my squad kills") is None
    assert W.looks_like_widget_request("make me a scoreboard with my squad kills")
    assert not W.looks_like_widget_request("show me pictures of a pangolin")
    assert not W.looks_like_widget_request("what is a counter in python")


def test_commands_on_existing_widgets():
    P = W.parse_widget_command
    assert P("plus one") == ("inc", "") and P("add one to chests") == ("inc", "chests")
    assert P("minus one") == ("dec", "") and P("undo that") == ("dec", "")
    assert P("close the chest counter") == ("close", "chest")
    assert P("close all widgets") == ("close_all", "") and P("remove all the counters") == ("close_all", "")
    assert P("reset the kills counter") == ("reset", "kills")
    assert P("open youtube") is None and P("what time is it") is None


def test_a_model_cannot_smuggle_anything_through_a_spec():
    spec = W.normalize({"kind": "counter", "title": "x" * 500, "value": "1e9", "color": "red; background:url(x)",
                        "hotkey": "a", "evil": "rm -rf /", "cmd": "calc.exe"})
    assert set(spec) == {"kind", "title", "color", "hotkey", "value", "step", "goal"}
    assert len(spec["title"]) == W.MAX_TITLE and spec["value"] == 999999
    assert spec["color"] == W.PALETTE[0]            # not a hex colour, so replaced
    assert spec["hotkey"] is None                   # a bare letter would break typing
    assert W.normalize({"kind": "shell", "cmd": "calc"}) is None
    assert W.normalize({"kind": "note", "text": ""}) is None
    assert W.normalize("not a dict") is None
    assert len(W.normalize({"kind": "checklist", "items": [str(i) for i in range(50)]})["items"]) == W.MAX_ITEMS


def test_extract_json_survives_chatter_and_fences():
    assert W.extract_json('Sure! ```json\n{"kind":"timer","seconds":45}\n``` hope that helps') == {"kind": "timer", "seconds": 45}
    assert W.extract_json("no json here") is None


def test_hotkeys_parse_and_never_take_a_bare_letter():
    assert W.parse_hotkey("f8") == (0, 0x77)
    assert W.parse_hotkey("ctrl+alt+f1") == (W.MOD_CONTROL | W.MOD_ALT, 0x70)
    assert W.parse_hotkey("Ctrl + Alt + F1") == W.parse_hotkey("ctrl+alt+f1")
    assert W.parse_hotkey("a") is None and W.parse_hotkey("garbage") is None
    assert W.with_shift("f8") == "shift+f8" and W.with_shift("shift+f8") is None
    assert W.with_shift("ctrl+alt+f1") == "ctrl+alt+shift+f1"
    assert W.default_hotkey({"ctrl+alt+f1"}) == "ctrl+alt+f2"


def test_time_and_hint_helpers():
    assert W.fmt_time(75) == "1:15" and W.fmt_time(3725) == "1:02:05" and W.fmt_time(0.2) == "0:01"
    assert W.match_hint("Chests opened", "chest") and not W.match_hint("Kills", "chest") and W.match_hint("Kills", "")


# ---------------------------------------------------------------- coach
def test_coach_commands():
    P = CO.parse_coach_command
    assert P("hey jarvis be my fortnite coach for this game") == ("start", "fortnite", None)
    assert P("be my coach") == ("start", "", None)
    assert P("coach me in valorant") == ("start", "valorant", None)
    assert P("be my fortnite coach and check every 20 seconds") == ("start", "fortnite", 20)
    assert P("be my fortnite coach every 2 seconds")[2] == CO.MIN_INTERVAL      # never faster than 10s
    assert P("stop coaching") == ("stop",) and P("turn coach mode off") == ("stop",)
    assert P("coach, where should i land") == ("ask", "where should i land")
    assert P("my coach is mean") is None and P("open youtube") is None


def test_coach_tips_are_cleaned_and_deduped():
    assert CO.clean_tip("PASS") == "" and CO.clean_tip("**pass.**") == "" and CO.clean_tip("") == ""
    assert CO.clean_tip("**Rotate now**, storm closes soon") == "Rotate now, storm closes soon"
    assert len(CO.clean_tip("Storm. " * 100)) <= CO.MAX_TIP_CHARS + 1
    assert CO.is_repeat("Rotate now, storm is closing", ["The storm is closing, rotate now"])
    assert not CO.is_repeat("Heal up first", ["Rotate now storm closing"])


class FakeEngine:
    """Stands in for CaptureEngine: hands the coach one frame and records who is holding capture."""

    def __init__(self):
        import numpy as np
        from jarvis_cat.capture import Frame, thumb_of
        img = np.zeros((90, 160, 3), np.uint8)
        self.frame = Frame(1, time.monotonic(), img, thumb_of(img), True, 0.0, (160, 90))
        self.stats, self.subs, self.holders = {"error": ""}, [], set()

    def subscribe(self, fn): self.subs.append(fn)
    def unsubscribe(self, fn): self.subs = [f for f in self.subs if f != fn]
    def hold(self, name): self.holders.add(name)
    def release(self, name): self.holders.discard(name)
    def latest(self): return self.frame
    def wait_for_frame(self, timeout=1.5): return self.frame


def _coach(reply, cfg=None):
    got = []
    eng = FakeEngine()
    c = CO.Coach(lambda png, game, q, recent, trigger="", activity="": reply(game, q, recent), eng,
                 {"min_gap_seconds": 0, "max_per_minute": 100, **(cfg or {})})
    c.tip.connect(lambda text, kind: got.append((text, kind)))
    return c, got


def _wait(cond, secs=2):
    end = time.time() + secs
    while time.time() < end and not cond():
        time.sleep(0.01)
    return cond()


def test_coach_speaks_only_when_there_is_something_to_say():
    replies = iter(["PASS", "Storm closes in 20 seconds, rotate now.", "Storm closes in 20 seconds, rotate now!"])
    c, got = _coach(lambda g, q, r: next(replies))
    c.start("fortnite", 30)
    for _ in range(3):
        c._dispatch("test", "", forced=False)
        assert _wait(lambda: not c.busy)
    assert got == [("Storm closes in 20 seconds, rotate now.", "tip")]   # PASS silent, repeat dropped


def test_coach_holds_capture_only_while_active():
    c, _ = _coach(lambda g, q, r: "PASS")
    c.start("x", 30)
    assert "coach" in c.engine.holders and c._on_frame in c.engine.subs
    c.stop("user")
    assert not c.engine.holders and c._on_frame not in c.engine.subs


def test_coach_one_request_at_a_time_and_pause():
    calls = []
    def slow(g, q, r):
        calls.append(1); time.sleep(0.15); return "Heal up."
    c, got = _coach(slow)
    c.start("fortnite", 30)
    c._dispatch("a", "", False); c._dispatch("b", "", False); c._dispatch("c", "", False)   # 2nd and 3rd land mid-flight
    assert _wait(lambda: not c.busy) and len(calls) == 1
    c.set_paused(True); c._dispatch("d", "", False)
    assert len(calls) == 1                           # paused: no look
    c.ask("where do i go"); assert _wait(lambda: len(got) >= 2)
    assert got[-1][1] == "answer"


def test_coach_gives_up_after_repeated_failures_and_ignores_stale_replies():
    ended = []
    def boom(g, q, r):
        raise ConnectionError("down")
    c, got = _coach(boom)
    c.ended.connect(lambda why: ended.append(why))
    c.start("x", 30)
    for _ in range(CO.FAIL_LIMIT):
        c._dispatch("t", "", False); assert _wait(lambda: not c.busy)
    assert ended == ["errors"] and not c.active
    c2, got2 = _coach(lambda g, q, r: (time.sleep(0.1), "Late tip.")[1])
    c2.start("x", 30); c2._dispatch("t", "", False); c2.stop("user")   # stopped while a reply was in flight
    time.sleep(0.3)
    assert got2 == []


def test_coach_sends_the_reason_and_activity_to_the_server():
    seen = []
    eng = FakeEngine()
    c = CO.Coach(lambda png, game, q, recent, trigger="", activity="": (seen.append((trigger, activity, bool(png))), "PASS")[1],
                 eng, {"min_gap_seconds": 0})
    c.start("x", 30)
    c._dispatch("a cue you taught me fired: storm", "", False)
    assert _wait(lambda: seen) and seen[0][0].startswith("a cue you taught me") and seen[0][2]


def _unit_thumb(v):
    import numpy as np
    return np.full((18, 32), v, np.uint8)


def test_planner_fires_when_a_scene_cut_settles_not_while_it_is_still_changing():
    P = CO.TriggerPlanner(heartbeat_s=999, min_gap_s=0, max_per_min=99)
    P.reset(0.0)
    fired, t = [], 0.0
    for i in range(40):                                  # 2 s of one steady dark scene
        t += 0.05
        fired.append(P.feed(t, _unit_thumb(30), 0.001))
    assert not any(fired)
    for i in range(10):                                  # a hard cut to a bright scene that keeps animating
        t += 0.05
        fired.append(P.feed(t, _unit_thumb(200), 0.3 if i < 3 else 0.02))
    assert not any(fired)                                # cut seen but it has not settled yet
    for i in range(30):                                  # then it holds still
        t += 0.05
        r = P.feed(t, _unit_thumb(200), 0.001)
        if r:
            P.note_sent(t)                                # what the coach does when it dispatches
        fired.append(r)
    assert sum(1 for f in fired if f) == 1 and "scene" in [f for f in fired if f][0]


def test_planner_check_in_needs_live_action_and_respects_gap_and_cap():
    P = CO.TriggerPlanner(heartbeat_s=5, min_gap_s=0, max_per_min=2)
    P.reset(0.0)
    t, out = 0.0, []
    for i in range(300):                                 # 15 s of a still screen: no check-ins at all
        t += 0.05
        out.append(P.feed(t, _unit_thumb(50), 0.0))
    assert not any(out)
    for i in range(200):                                 # then live action
        t += 0.05
        r = P.feed(t, _unit_thumb(50 + i % 7), 0.05)
        if r:
            P.note_sent(t); out.append(r)
    assert 1 <= len([o for o in out if o]) <= 2          # capped at 2 a minute
    assert P.allowed(t, forced=True)                     # your own question still goes through


def test_planner_min_gap_blocks_back_to_back_looks():
    P = CO.TriggerPlanner(heartbeat_s=1, min_gap_s=10, max_per_min=99)
    P.reset(0.0)
    P.note_sent(5.0)
    assert not P.allowed(8.0) and P.allowed(15.5) and P.allowed(8.0, forced=True)


def test_activity_words():
    assert CO.activity_word(0.0) == "calm" and CO.activity_word(0.03) == "moderate" and CO.activity_word(0.2) == "busy"


# ---------------------------------------------------------------- controller routing
from tests_cat.test_controller import FakeClient, make, wait   # noqa: E402


class WidgetClient(FakeClient):
    def __init__(self):
        super().__init__()
        self.designed = []

    def widget_spec(self, text):
        self.designed.append(text)
        return {"kind": "counter", "title": "Squad kills", "exec": "calc.exe"}

    def coach_tip(self, png, game="", question="", recent=None, trigger="", activity=""):
        return "PASS"


class FakeOverlays:
    def __init__(self, n=0):
        self.n, self.calls = n, []

    def count(self):
        return self.n

    def spawn(self, spec, announce=True):
        self.calls.append(("spawn", spec)); self.n += 1; return "w1"

    def bump(self, hint, delta):
        self.calls.append(("bump", hint, delta)); return True, "3 chests opened"

    def close_all(self):
        self.calls.append(("close_all",)); return 2

    def open_coach(self, game):
        self.calls.append(("open_coach", game))

    def coach_text(self, t):
        self.calls.append(("coach_text", t))

    def coach_window(self):
        return None


class FakeSenses:
    def __init__(self, overlays):
        self.overlays, self.handled = overlays, []

    def handle(self, cmd):
        self.handled.append(cmd)
        return {"learn": "Drag a box.", "forget": "Forgot 1 cue.", "list": "Watching for: chest."}[cmd[0]]


def routed():
    ctrl = make()
    ctrl.client = WidgetClient()
    ctrl.overlays = FakeOverlays()
    ctrl.coach.start = lambda game="", interval=None: ctrl.overlays.calls.append(("coach_start", game, interval))
    ctrl.senses = FakeSenses(ctrl.overlays)
    ctrl.coach.active = False
    ctrl.speak = lambda text: ctrl.overlays.calls.append(("said", text))
    return ctrl


def no_overlay_calls(ctrl):
    return [c for c in ctrl.overlays.calls if c[0] != "said"] == []


def test_chest_counter_request_never_reaches_chat():
    ctrl = routed()
    ctrl.submit("show me a counter for every chest i open")
    kinds = [c[0] for c in ctrl.overlays.calls]
    assert kinds == ["spawn"] and ctrl.overlays.calls[0][1]["title"] == "Chests opened"
    assert ctrl.client.sent == []


def test_plus_one_bumps_only_when_a_counter_exists():
    ctrl = routed()
    ctrl.submit("plus one")                              # nothing up, so this is just a normal message
    assert wait(lambda: ctrl.client.sent) and no_overlay_calls(ctrl)
    ctrl = routed(); ctrl.overlays.n = 1
    ctrl.submit("plus one")
    assert ctrl.overlays.calls[0] == ("bump", "", 1) and ctrl.client.sent == []
    ctrl.submit("close all widgets")
    assert ("close_all",) in ctrl.overlays.calls


def test_coach_request_starts_the_coach_with_the_game():
    ctrl = routed()
    ctrl.submit("hey jarvis be my fortnite coach for this game")
    assert ("open_coach", "fortnite") in ctrl.overlays.calls
    assert ("coach_start", "fortnite", 20) in ctrl.overlays.calls
    assert ctrl.client.sent == []


def test_unreadable_widget_goes_to_the_server_and_comes_back_validated():
    ctrl = routed()
    ctrl.submit("make me a scoreboard with my squad kills")
    assert wait(lambda: ctrl.client.designed)
    assert wait(lambda: any(c[0] == "spawn" for c in ctrl.overlays.calls))
    spec = [c for c in ctrl.overlays.calls if c[0] == "spawn"][0][1]
    assert spec["kind"] == "counter" and "exec" not in spec      # the model's extra key was stripped


def test_everything_else_still_behaves_as_before():
    ctrl = routed()
    ctrl.submit("show me pictures of a pangolin")        # still the cat's own local action
    assert no_overlay_calls(ctrl) and ctrl.client.sent == []
    ctrl = routed()
    ctrl.submit("what's the capital of france")           # still goes to Jarvis
    assert wait(lambda: ctrl.client.sent) and no_overlay_calls(ctrl)


def test_cue_commands_go_to_senses_and_never_to_chat():
    ctrl = routed()
    ctrl.submit("learn it")
    ctrl.submit("forget the chest cue")
    ctrl.submit("what are you watching for")
    assert [c[0] for c in ctrl.senses.handled] == ["learn", "forget", "list"]
    assert ctrl.client.sent == [] and no_overlay_calls(ctrl)


def test_first_counter_gets_a_one_time_teach_hint():
    ctrl = routed()
    said = []
    ctrl.say = lambda text, ms=0: said.append(text)
    ctrl.submit("show me a counter for every chest i open")
    ctrl.submit("show me a counter for every kill i get")
    assert len([s for s in said if "learn it" in s]) == 1
