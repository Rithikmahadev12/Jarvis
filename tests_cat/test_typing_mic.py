"""Typing must not be interrupted by the open microphone."""
from tests_cat.test_controller_voice import make


def hear(ctrl, words):
    """One hands-free clip, delivered the way the mic thread and STT worker do it."""
    ctrl._stt_handsfree = True
    ctrl.on_transcript(words)


def recorder(ctrl):
    said = []
    ctrl.say = lambda text, ttl=0: said.append(text)
    return said


def test_noise_on_the_open_mic_is_ignored_quietly():
    ctrl = make()
    ctrl.start_conversation()
    said = recorder(ctrl)
    ctrl.session.mark_busy()
    hear(ctrl, "")
    assert said == [] and ctrl.session.state == "listening"


def test_a_real_transcription_error_is_still_shown():
    ctrl = make()
    ctrl.start_conversation()
    said = recorder(ctrl)
    ctrl._stt_error = "HTTPError: 500"
    hear(ctrl, "")
    assert said == ["HTTPError: 500"]


def test_talk_button_still_says_it_did_not_catch_that():
    ctrl = make()
    said = recorder(ctrl)
    ctrl.on_transcript("")
    assert said == ["didn't catch that"]


def test_typing_closes_the_mic_and_drops_the_late_clip():
    ctrl = make()
    ctrl.start_conversation()
    ctrl.on_typing("h")
    assert not ctrl.session.active
    said = recorder(ctrl)
    hear(ctrl, "thank you")
    assert said == [] and ctrl.client.sent == []


def test_cat_does_not_go_to_sleep_while_an_answer_is_on_the_way():
    import threading
    from tests_cat.test_controller import wait
    ctrl, gate = make(), threading.Event()
    ctrl.ghost = True
    ctrl.client.chat = lambda msg, screen="": (gate.wait(3), "Four, Sir.")[1]
    ctrl.submit("what is two plus two")
    ctrl._sleep_ghost()                    # the timer that typing started fires mid-request
    assert ctrl.pet.isVisible()
    gate.set()
    assert wait(lambda: ctrl.current)
    assert ctrl.current["body"] == "Four, Sir."


def test_a_typed_message_reaches_the_server_and_shows_the_answer():
    from tests_cat.test_controller import wait
    ctrl = make()
    ctrl.submit("what is two plus two")
    assert wait(lambda: ctrl.client.sent and ctrl.current)
