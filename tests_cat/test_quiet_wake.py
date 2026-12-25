"""Hey Jarvis with no cat, "hey jarvis cat" with one, and typing from the notch."""
import json
import urllib.error
import urllib.request

import numpy as np

from tests_cat.test_controller import wait
from tests_cat.test_controller_voice import make

from jarvis_cat import notch_ask, voice
from jarvis_cat.controller import wake_phrase


def quiet_setup():
    ctrl = make()
    ctrl.pet.hide()
    cards = []
    ctrl.notch.wake = lambda: None
    ctrl.notch.card = lambda title, text="": (cards.append(text) or True)
    ctrl.watcher.start = lambda: None
    ctrl._load_pending = lambda: None
    return ctrl, cards


def test_wake_phrase():
    assert wake_phrase("Hey Jarvis, what time is it?") == (False, "what time is it?")
    assert wake_phrase("hey jarvis cat") == (True, "")
    assert wake_phrase("Cat.") == (True, "")
    assert wake_phrase("Jarvis, cat, what time is it") == (True, "what time is it")
    assert wake_phrase("cat videos please") == (False, "cat videos please")


def test_hey_jarvis_listens_without_the_cat_and_answers_in_the_notch():
    ctrl, cards = quiet_setup()
    ctrl.cfg["look"] = "cat"
    ctrl.on_double_clap()
    assert ctrl.ghost and ctrl.session.active and not ctrl.bar.isVisible()
    assert ctrl.speaker.said == []
    ctrl.on_transcript("hey jarvis, what is two plus two")
    assert wait(lambda: "Done, Sir." in cards)
    assert not ctrl.card.isVisible() and not ctrl.bubble.isVisible()


def test_saying_cat_brings_the_cat():
    ctrl, _ = quiet_setup()
    ctrl.on_double_clap()
    ctrl.on_transcript("Cat.")
    assert not ctrl.ghost and ctrl.client.sent == []


def test_room_level_is_known_before_listening_starts():
    heard = []
    s = voice.VoiceSession(None, heard.append, lambda why: None)
    quiet, loud = np.full(1280, 0.001, "float32"), np.full(1280, 0.2, "float32")
    for i in range(20):
        s.feed(quiet, i * 0.08)
    s.start(2.0)
    for i, block in enumerate([loud] * 6 + [quiet] * 20):
        s.feed(block, 2.0 + i * 0.08)
    assert heard                       # speech from the very first block still counts


def test_notch_chat_box_reaches_jarvis_and_refuses_web_pages():
    ctrl, _ = quiet_setup()
    server = notch_ask.start(ctrl.answer_from_notch, port=0)
    url = "http://127.0.0.1:%d/ask" % server.server_address[1]

    def post(headers):
        req = urllib.request.Request(url, data=json.dumps({"text": "what is two plus two"}).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=3) as r:
            return json.loads(r.read())

    try:
        assert post({"X-Jarvis-Island": "1"}) == {"reply": "Done, Sir."}
        for bad in ({}, {"X-Jarvis-Island": "1", "Origin": "https://example.com"}):
            try:
                post(bad)
                raise AssertionError("accepted")
            except urllib.error.HTTPError as exc:
                assert exc.code == 403
    finally:
        server.shutdown()
