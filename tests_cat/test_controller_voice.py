import time

from tests_cat.test_controller import FakeClient, make as make_base, wait

from jarvis_cat import actions, guard, voice


class FakeSpeaker:
    available = True

    def __init__(self):
        self.speaking, self.said, self.stops = False, [], 0

    def speak(self, text, on_done=None):
        self.said.append(text)
        if on_done:
            on_done()                      # finishes instantly
        return True

    def stop(self):
        self.stops += 1
        self.speaking = False


def make():
    ctrl = make_base()
    ctrl.speaker = FakeSpeaker()
    ctrl.session.speaker = ctrl.speaker
    ctrl.listener = object()               # pretend the mic is open
    return ctrl


def record_actions(monkeypatch):
    ran = []
    monkeypatch.setattr(actions, "run", lambda a: (ran.append(a) or (True, a.spoken)))
    return ran


def test_pictures_request_is_done_locally_and_never_reaches_the_server(monkeypatch):
    ctrl, ran = make(), record_actions(monkeypatch)
    ctrl.submit("show me pictures of a pangolin")
    assert wait(lambda: ran)
    assert ran[0].kind == "images" and "pangolin" in ran[0].target
    time.sleep(0.1)
    assert ctrl.client.sent == []          # no Render round trip, no instructions handed back


def test_open_and_search_and_youtube_are_local_too(monkeypatch):
    ctrl, ran = make(), record_actions(monkeypatch)
    for phrase in ("open youtube dot com", "search for best ramen in portland", "play lofi beats on youtube"):
        ctrl.submit(phrase)
    assert wait(lambda: len(ran) == 3) and ctrl.client.sent == []


def test_normal_questions_still_go_to_jarvis(monkeypatch):
    ctrl, ran = make(), record_actions(monkeypatch)
    ctrl.submit("what do I have on my calendar tomorrow")
    assert wait(lambda: ctrl.client.sent) and ran == []


def test_every_message_to_jarvis_carries_the_no_invented_links_rule():
    ctrl = make()
    ctrl.submit("what is the best link for a tony stark wallpaper")
    assert wait(lambda: ctrl.client.sent)
    assert guard.NO_INVENTED_LINKS in ctrl.client.sent[0]


def test_invented_link_in_a_reply_never_reaches_the_card():
    ctrl = make()
    ctrl.client.chat = lambda msg, screen="": "Sure. Here it is: https://example.com/tonystark.jpg enjoy"
    ctrl.submit("what is the best link for a tony stark wallpaper")
    assert wait(lambda: ctrl.current)
    assert "example.com" not in ctrl.current["body"] and guard.REMOVED in ctrl.current["body"]


def test_spoken_request_gets_a_spoken_answer_then_listening_resumes():
    ctrl = make()
    ctrl.start_conversation()
    assert ctrl.session.state == "listening"
    ctrl.on_transcript("tell me something interesting")
    assert wait(lambda: ctrl.speaker.said)
    assert ctrl.speaker.said == ["Done, Sir."]
    assert wait(lambda: ctrl.session.state == "listening")


def test_typed_request_is_read_aloud_without_opening_the_mic():
    ctrl = make()
    ctrl.submit("tell me something interesting")
    assert wait(lambda: ctrl.speaker.said)
    assert ctrl.speaker.said == ["Done, Sir."]
    assert not ctrl.session.active


def test_speak_never_keeps_typed_replies_silent():
    ctrl = make()
    ctrl.vcfg["speak"] = "never"
    ctrl.submit("tell me something interesting")
    assert wait(lambda: ctrl.current)
    assert ctrl.speaker.said == []


def test_push_to_talk_reply_is_read_aloud_even_without_a_conversation():
    ctrl = make()
    ctrl.on_transcript("tell me something interesting")
    assert wait(lambda: ctrl.speaker.said == ["Done, Sir."])


def test_local_action_in_conversation_is_confirmed_aloud_and_listening_resumes(monkeypatch):
    ctrl, ran = make(), record_actions(monkeypatch)
    ctrl.start_conversation()
    ctrl.on_transcript("show me pictures of tony stark")
    assert wait(lambda: ctrl.speaker.said) and ctrl.speaker.said == ["Here are pictures of tony stark"]
    assert wait(lambda: ctrl.session.state == "listening")


def test_goodbye_ends_the_conversation_and_stop_only_hushes():
    ctrl = make()
    ctrl.start_conversation()
    ctrl.on_transcript("stop")
    assert ctrl.session.active and ctrl.session.state == "listening"
    ctrl.on_transcript("that's all")
    assert not ctrl.session.active and "I'll be here" in ctrl.speaker.said[-1]
    assert ctrl.client.sent == []          # neither phrase was sent to Jarvis


def test_lets_talk_starts_the_conversation_from_text_or_voice():
    ctrl = make()
    ctrl.submit("let's talk")
    assert ctrl.session.active and ctrl.client.sent == []
    ctrl.session.end("stopped")
    ctrl.on_transcript("talk to me")
    assert ctrl.session.active


def test_offline_brain_does_not_leave_the_mic_stuck_busy():
    ctrl = make(); ctrl.brain_ok = False; ctrl.brain_msg = "server exited"
    ctrl.start_conversation()
    ctrl.on_transcript("hello jarvis how are you")
    assert ctrl.session.state == "listening"


def test_unheard_audio_resumes_listening():
    ctrl = make()
    ctrl.start_conversation()
    ctrl.session.mark_busy()
    ctrl.on_transcript("")
    assert ctrl.session.state == "listening"


def test_watchdog_unsticks_a_hung_turn_and_a_clap_silences_the_cat():
    ctrl = make()
    ctrl.start_conversation()
    ctrl.session.mark_busy(now=time.monotonic() - 1000)
    ctrl._watch()
    assert ctrl.session.state == "listening"
    ctrl.speaker.speaking = True
    ctrl.on_double_clap()
    assert ctrl.speaker.speaking is False and ctrl.session.active


def test_hiding_the_cat_and_shutdown_end_the_conversation():
    ctrl = make()
    ctrl.start_conversation()
    ctrl.hide_cat()
    assert not ctrl.session.active
    ctrl.pet.hide()                        # the stub's dismiss() does not hide the fake window
    ctrl.start_conversation()              # cat hidden, so this must refuse
    assert not ctrl.session.active


def test_no_mic_means_no_conversation_but_no_crash():
    ctrl = make(); ctrl.listener = None
    ctrl.start_conversation()
    assert not ctrl.session.active
