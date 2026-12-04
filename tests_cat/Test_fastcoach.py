"""Fast coach: the frame gate, newest-frame-wins, stale and spacing rules, boot, heartbeat, fallback. No display, no network."""
import time

from tests_cat import qtstub
qtstub.install()

from jarvis_cat import coach as CO   # noqa: E402


def _wait(cond, secs=2.0):
    end = time.time() + secs
    while time.time() < end and not cond():
        time.sleep(0.01)
    return cond()


def make(reply=lambda *a: "Rotate now, storm closing.", session=None, alive=True, server=lambda *a: "Heal up."):
    now = [100.0]
    calls = {"direct": [], "server": [], "session": 0, "ka": 0}

    def ask_direct(url, model, prompt, jpeg):
        calls["direct"].append((url, model, prompt, jpeg))
        return reply(url, model, prompt, jpeg)

    def ask_server(jpeg, game, q, recent):
        calls["server"].append((jpeg, game, q))
        return server(jpeg, game, q)

    def open_session():
        calls["session"] += 1
        return session() if session else {"ready": True, "url": "https://11434-abc.e2b.app", "model": "moondream"}

    def keepalive():
        calls["ka"] += 1
        return alive

    c = CO.FastCoach(ask_server, lambda w: ("JPEG" + str(w), bytes([10] * 576)), open_session, keepalive, ask_direct,
                     fps=2, tip_gap=6, clock=lambda: now[0])
    got = []
    c.tip.connect(lambda text, kind: got.append((text, kind)))
    c.active, c.mode, c.url, c.model = True, "direct", "https://11434-abc.e2b.app", "moondream"
    return c, got, calls, now


def still(v=10):
    return bytes([v] * 576)


def test_helpers():
    assert CO.frame_delta(still(10), still(10)) == 0
    assert CO.frame_delta(still(10), still(20)) == 10
    assert CO.frame_delta(None, still(10)) == 255 and CO.frame_delta(b"ab", b"abc") == 255
    assert CO.clamp_fps(99) == CO.MAX_FPS and CO.clamp_fps(0) == CO.MIN_FPS and CO.clamp_fps("x") == CO.DEFAULT_FPS
    assert CO.clamp_gap(1) == CO.MIN_TIP_GAP and CO.clamp_gap(None) == CO.TIP_GAP
    p = CO.fast_prompt("fortnite", "", ["Rotate now"])
    assert "fortnite" in p and "PASS" in p and "Rotate now" in p
    q = CO.fast_prompt("", "where should I land?", [])
    assert "where should I land?" in q and "PASS" not in q


def test_gate_skips_unchanged_frames_but_refreshes_when_idle():
    c, got, calls, now = make()
    assert c.on_frame("a", still(10))                    # first frame always goes
    assert c.process_one()
    assert not c.on_frame("b", still(11))                # barely moved: skipped
    assert c.on_frame("c", still(40))                    # real change: goes
    c.process_one()
    now[0] += CO.IDLE_REFRESH + 1
    assert c.on_frame("d", still(41))                    # nothing moved but it has been a while: look again


def test_newest_frame_wins_while_the_model_is_busy():
    c, got, calls, now = make()
    c.on_frame("old", still(10))
    c.on_frame("newer", still(60))
    c.on_frame("newest", still(120))
    assert c.process_one()
    assert [d[3] for d in calls["direct"]] == ["newest"] and not c.process_one()   # one request, the freshest frame


def test_tip_is_spoken_then_spaced_deduped_and_pass_is_silent():
    replies = iter(["PASS", "Rotate now, storm closing.", "Storm is closing, rotate now!", "Heal up before pushing."])
    c, got, calls, now = make(reply=lambda *a: next(replies))
    def step(v, dt=3):
        now[0] += dt
        c.on_frame("f", still(v)); c.process_one()
    step(10); assert got == []                           # PASS says nothing
    step(60); assert got == [("Rotate now, storm closing.", "tip")]
    step(120); assert len(got) == 1                      # repeat of the last tip, dropped
    step(200, dt=1); assert len(got) == 1                # fresh tip but inside TIP_GAP, dropped
    assert c.latency >= 0


def test_stale_reply_is_dropped():
    c, got, calls, now = make()
    c.on_frame("f", still(50))
    def slow(*a):
        now[0] += CO.MAX_AGE + 2                         # the model took too long: the moment has passed
        return "Rotate now."
    c._ask_direct = slow
    c.process_one()
    assert got == []


def test_question_is_answered_even_when_nothing_changed_and_even_when_paused():
    c, got, calls, now = make(reply=lambda *a: "Land at Tilted, it is quiet.")
    c.on_frame("f", still(10)); c.process_one()
    c.paused = True
    c.ask("where should I land")
    assert c.process_one()
    assert got[-1] == ("Land at Tilted, it is quiet.", "answer")
    assert "where should I land" in calls["direct"][-1][2] and calls["direct"][-1][3] == "JPEG" + str(CO.ASK_WIDTH)


def test_direct_failures_fall_back_to_the_slow_path_then_give_up():
    def boom(*a):
        raise ConnectionError("sandbox gone")
    c, got, calls, now = make(reply=boom, server=lambda *a: "Heal up.")
    gave_up = []
    c._give_up.connect(lambda: gave_up.append(1))
    for i in range(CO.FAIL_LIMIT):
        c.on_frame("f", still(10 + 40 * i)); c.process_one()
    assert c.mode == "server" and any(k == "status" and "slow path" in t for t, k in got)
    now[0] += CO.SERVER_GAP + 1
    c.on_frame("g", still(10)); c.process_one()           # slow path works
    assert calls["server"] and got[-1] == ("Heal up.", "tip")
    c2, got2, calls2, now2 = make(reply=boom, server=boom)
    gave2 = []
    c2._give_up.connect(lambda: gave2.append(1))
    for i in range(CO.FAIL_LIMIT):
        c2.on_frame("f", still(10 + 40 * i)); c2.process_one()
    assert c2.mode == "server"
    for i in range(CO.FAIL_LIMIT):
        now2[0] += CO.SERVER_GAP + 1
        c2.on_frame("f", still(10)); c2.process_one()
    assert gave2 == [1]


def test_slow_path_is_throttled():
    c, got, calls, now = make()
    c.mode = "server"
    c.on_frame("a", still(10)); c.process_one()
    now[0] += 2
    c.on_frame("b", still(10)); assert not c.process_one()     # inside SERVER_GAP: frame dropped, nothing sent
    assert len(calls["server"]) == 1


def test_boot_polls_until_ready_then_goes_direct():
    CO.BOOT_POLL, old = 0.01, CO.BOOT_POLL
    try:
        n = {"i": 0}
        def sess():
            n["i"] += 1
            return {"ready": n["i"] >= 3, "url": "https://11434-xyz.e2b.app", "model": "moondream"}
        c, got, calls, now = make(session=sess)
        c.active, c.mode = False, "boot"
        c.start("fortnite")
        assert _wait(lambda: c.mode == "direct")
        assert c.url == "https://11434-xyz.e2b.app" and calls["session"] == 3
        assert got[0] == ("Waking Jarvis's PC\u2026", "status") and any("frames a second" in t for t, k in got)
        c.stop("user")
    finally:
        CO.BOOT_POLL = old


def test_boot_failure_falls_back_to_the_server_path():
    def sess():
        raise RuntimeError("Jarvis's sandbox PC isn't set up (E2B_API_KEY missing).")
    c, got, calls, now = make(session=sess)
    c.active, c.mode = False, "boot"
    c.start("fortnite")
    assert _wait(lambda: c.mode == "server")
    assert any("E2B_API_KEY" in t for t, k in got)
    c.stop("user")


def test_heartbeat_rewakes_a_reaped_sandbox():
    c, got, calls, now = make(alive=False)
    CO.BOOT_POLL, old = 0.01, CO.BOOT_POLL
    try:
        c._keepalive_work(c._gen)
        assert calls["ka"] == 1 and calls["session"] == 1          # sandbox gone: asked for a fresh session
        assert any("went to sleep" in t for t, k in got)
        assert _wait(lambda: c.mode == "direct")
    finally:
        CO.BOOT_POLL = old


def test_nothing_is_captured_while_waking_or_paused_or_stopped():
    c, got, calls, now = make()
    seen = []
    c._grab_fast = lambda w: (seen.append(w), ("J", still(10)))[1]
    c.mode = "boot"; c._capture(); assert seen == []
    c.mode = "direct"; c.paused = True; c._capture(); assert seen == []
    c.paused = False; c.active = False; c._capture(); assert seen == []
    c.active = True; c._capture(); assert seen == [CO.FRAME_WIDTH]


def test_stop_clears_pending_frame_and_ends():
    c, got, calls, now = make()
    ended = []
    c.ended.connect(lambda why: ended.append(why))
    c.on_frame("f", still(10))
    c.stop("user")
    assert ended == ["user"] and not c.active and not c.process_one()
