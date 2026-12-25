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
