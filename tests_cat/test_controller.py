import threading, time
from tests_cat import qtstub
qtstub.install()

from jarvis_cat import config, controller as C   # noqa: E402


class FakeClient:
    def __init__(self):
        self.sent, self.decisions, self.answers = [], [], []

    def chat(self, msg, screen=""):
        self.sent.append(msg)
        return "Done, Sir."

    def decide(self, i, d):
        self.decisions.append((i, d)); return True, ""

    def answer(self, i, c):
        self.answers.append((i, c)); return True, ""

    def nudge(self):
        return "Sir, standup in 5 minutes."

    def pending(self):
        return {"pending": [{"id": "p1", "title": "Run a command", "detail": "$ ls", "canAlways": True}]}


def make():
    cfg = config.load(); cfg["spawn_server"] = False
    ctrl = C.Controller(object(), cfg)
    ctrl.client = FakeClient()
    ctrl.brain_ok = True
    for w in (ctrl.bar, ctrl.card, ctrl.bubble):
        w.place_near = lambda *a, **k: "above"
    ctrl.card.configure = lambda *a, **k: None   # real layout needs Qt
    ctrl.pet.show()          # pretend the cat is on screen
    return ctrl


def wait(cond, secs=2):
    end = time.time() + secs
    while time.time() < end and not cond():
        time.sleep(0.01)
    return cond()


def test_chip_and_text_submit_reach_jarvis_with_context():
    ctrl = make(); ctrl.ctx_window = "Inbox - Gmail"
    real_timer = C.QTimer
    C.QTimer = type("T", (), {"singleShot": staticmethod(lambda ms, fn: fn())})
    try:
        ctrl.submit("@reply")
    finally:
        C.QTimer = real_timer
    assert wait(lambda: ctrl.client.sent)
    assert "draft a reply" in ctrl.client.sent[0] and 'Inbox - Gmail' in ctrl.client.sent[0]
    assert ctrl.card.isVisible() and ctrl.current["body"] == "Done, Sir."


def test_offline_brain_does_not_send():
    ctrl = make(); ctrl.brain_ok = False; ctrl.brain_msg = "server exited"
    ctrl.submit("hello")
    time.sleep(0.1)
    assert ctrl.client.sent == []


def test_approval_card_allow_deny_always():
    ctrl = make()
    ctrl.on_approval_event("approval", {"id": "a1", "title": "Run a command", "detail": "$ dir", "canAlways": True})
    labels = [b[0] for b in ctrl.current["buttons"]]
    assert labels == ["Deny", "Always", "Allow"] and ctrl.current["mono"]
    dict_btn = {b[0]: b[1] for b in ctrl.current["buttons"]}
    dict_btn["Allow"]()
    assert wait(lambda: ctrl.client.decisions == [("a1", "allow")])
    assert not ctrl.card.isVisible()


def test_question_options_use_answer_endpoint():
    ctrl = make()
    ctrl.on_approval_event("approval", {"id": "q1", "title": "Which one?", "options": ["Red", "Blue"]})
    {b[0]: b[1] for b in ctrl.current["buttons"]}["Blue"]()
    assert wait(lambda: ctrl.client.answers == [("q1", "Blue")])


def test_urgent_approval_preempts_reply_and_reply_returns_after():
    ctrl = make()
    ctrl.on_reply("reply", "long answer")
    assert ctrl.current["body"] == "long answer"
    ctrl.on_approval_event("approval", {"id": "a2", "title": "Allow?", "detail": "x"})
    assert ctrl.current["key"] == "a2" and len(ctrl.queue) == 1
    ctrl.on_approval_event("resolved", {"id": "a2", "status": "approved"})
    assert ctrl.current["body"] == "long answer"


def test_duplicate_and_hidden_cat_approvals_ignored():
    ctrl = make()
    e = {"id": "a3", "title": "t", "detail": "d"}
    ctrl.on_approval_event("approval", e); ctrl.on_approval_event("approval", e)
    assert ctrl.queue == []
    ctrl.close_card(); ctrl.pet.hide()
    ctrl.on_approval_event("approval", {"id": "a4", "title": "t"})
    assert ctrl.current is None


def test_nudge_dedupes_and_offers_handoff():
    ctrl = make()
    ctrl.on_nudge("Sir, standup in 5 minutes.")
    btn = {b[0]: b[1] for b in ctrl.current["buttons"]}
    btn["Hand it off"]()
    assert wait(lambda: ctrl.client.sent and "standup" in ctrl.client.sent[0])
    ctrl.on_nudge("Sir, standup in 5 minutes.")
    assert ctrl.current is None or ctrl.last_nudge == "Sir, standup in 5 minutes."


def test_hold_shutdown_cleans_up_once():
    ctrl = make()
    stopped = []
    ctrl.server.shutdown = lambda: stopped.append("server")
    ctrl.app = type("A", (), {"quit": lambda s: stopped.append("quit")})()
    ctrl.shutdown(); ctrl.shutdown()
    ctrl._finish()
    assert stopped == ["server", "quit"] and ctrl.shutting_down


def test_send_request_asks_first_and_types_only_after_send(monkeypatch):
    from jarvis_cat import hands
    ctrl = make(); ctrl.ctx_window = "tweaker - Discord"; ctrl.ctx_hwnd = 4242
    monkeypatch.setattr(hands, "SUPPORTED", True)
    C.hands.SUPPORTED = True
    typed = []
    monkeypatch.setattr(hands, "type_into", lambda h, t, e: (typed.append((h, t, e)) or (True, "sent")))
    shown = []
    ctrl.present = lambda item, urgent=False: shown.append(item)
    ctrl.submit("text this person hi")
    assert ctrl.client.sent == []                 # never went to the server
    assert typed == []                            # nothing typed before approval
    assert shown and "hi" in shown[0]["body"] and "tweaker - Discord" in shown[0]["body"]
    send_cb = [cb for label, cb, _ in shown[0]["buttons"] if label == "Send"][0]
    send_cb()
    assert wait(lambda: typed) and typed == [(4242, "hi", True)]


def test_parse_send_ignores_normal_requests():
    from jarvis_cat import hands
    assert hands.parse_send("text this person hi") == ("this person", "hi")
    assert hands.parse_send("dm jailbroker: hey") == ("jailbroker", "hey")
    assert hands.parse_send("text hi") == ("", "hi")
    assert hands.parse_send("text me a summary of this") is None
    assert hands.parse_send("what's the weather") is None
    assert hands.parse_send("@reply") is None


def test_settled_screen_is_kept_only_while_the_cat_is_out():
    ctrl = make()
    ctrl.watcher.grab_png_b64 = lambda: "QUJD"
    ctrl.on_screen_settled()
    assert ctrl.settled_png_b64 == "QUJD" and ctrl.settled_at > 0
    ctrl.settled_png_b64 = ""
    ctrl.pet.hide()
    ctrl.on_screen_settled()
    assert ctrl.settled_png_b64 == ""
