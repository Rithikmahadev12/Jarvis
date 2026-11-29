import time

from tests_cat.test_controller import wait
from tests_cat.test_controller_voice import make

from jarvis_cat import guard, ideas


def test_business_requests_are_recognised():
    for t in ("find more ways for me to earn money", "find ways to make money", "start a business",
              "I want to start a business", "give me a business idea", "make me money", "any side hustle ideas",
              "come up with a way to earn money", "hey jarvis find me some ways to make extra money"):
        assert ideas.is_business_request(t), t


def test_ordinary_requests_are_not_business_pitches():
    for t in ("what's the weather", "earn status", "did I make money yesterday", "how much money did I make this week",
              "how do taxes work on side hustle income", "open youtube", "text this person hi", "show me pictures of money"):
        assert not ideas.is_business_request(t), t


def test_verdicts():
    for t in ("yes", "Yeah", "build it", "do it", "I like it", "sounds good", "yes please", "go ahead"):
        assert ideas.verdict(t) == "yes", t
    for t in ("another one", "something else", "I don't like it", "next idea", "what else"):
        assert ideas.verdict(t) == "another", t
    for t in ("no", "nope", "cancel", "no thanks", "forget it"):
        assert ideas.verdict(t) == "no", t
    for t in ("yes but make it cheaper", "what's the weather", "tell me more about the second step"):
        assert ideas.verdict(t) is None, t


def test_prompts_keep_the_safety_rails():
    p = ideas.pitch_prompt(["Pet photo prints"])
    assert "ONE concrete" in p and "Do NOT start anything" in p and "improve_earning" in p and "Pet photo prints" in p
    b = ideas.build_prompt("Name: Pet Photo Prints\nWhat it is: ...")
    assert "Allow card" in b and "Never move or spend my money" in b and "Pet Photo Prints" in b
    assert ideas.idea_title("Name: **Pet Photo Prints**\nWhat it is: x") == "Pet Photo Prints"


def buttons(ctrl):
    return {b[0]: b[1] for b in ctrl.current["buttons"]}


def test_pitch_then_yes_builds_with_the_idea_and_the_rails():
    ctrl = make()
    ctrl.client.chat = lambda msg, screen="": (ctrl.client.sent.append(msg), "Name: Pet Photo Prints\nWho pays: owners")[1]
    ctrl.submit("find more ways for me to earn money")
    assert wait(lambda: ctrl.current and ctrl.current["title"] == "Business idea")
    assert "Do NOT start anything" in ctrl.client.sent[0] and guard.NO_INVENTED_LINKS in ctrl.client.sent[0]
    assert set(buttons(ctrl)) == {"No", "Another", "Build it"}
    buttons(ctrl)["Build it"]()
    assert wait(lambda: len(ctrl.client.sent) == 2)
    assert "I like this idea" in ctrl.client.sent[1] and "Pet Photo Prints" in ctrl.client.sent[1]
    assert "Allow card" in ctrl.client.sent[1] and ctrl.pending_idea == ""


def test_voice_yes_works_without_touching_the_card_and_another_does_not_repeat():
    ctrl = make()
    replies = iter(["Name: Idea One\nx", "Name: Idea Two\ny", "ok"])
    ctrl.client.chat = lambda msg, screen="": (ctrl.client.sent.append(msg), next(replies))[1]
    ctrl.start_conversation()
    ctrl.on_transcript("start a business")
    assert wait(lambda: ctrl.pending_idea.startswith("Name: Idea One"))
    ctrl.on_transcript("something else")
    assert wait(lambda: ctrl.pending_idea.startswith("Name: Idea Two"))
    assert "Idea One" in ctrl.client.sent[1] and "do not repeat" in ctrl.client.sent[1]
    ctrl.on_transcript("yes build it")
    assert wait(lambda: len(ctrl.client.sent) == 3) and "Idea Two" in ctrl.client.sent[2]
    assert any("Allow card" in s for s in ctrl.speaker.said)


def test_no_drops_it_and_a_stray_yes_afterwards_is_just_a_normal_message():
    ctrl = make()
    ctrl.client.chat = lambda msg, screen="": (ctrl.client.sent.append(msg), "Name: Idea One\nx")[1]
    ctrl.submit("find ways to make money")
    assert wait(lambda: ctrl.pending_idea)
    buttons(ctrl)["No"]()
    assert ctrl.pending_idea == "" and ctrl.passed_ideas == ["Idea One"]
    n = len(ctrl.client.sent)
    ctrl.submit("yes")
    assert wait(lambda: len(ctrl.client.sent) == n + 1) and "I like this idea" not in ctrl.client.sent[-1]


def test_an_old_pitch_expires():
    ctrl = make()
    ctrl.pending_idea, ctrl.pending_at = "Name: Old", time.time() - 2000
    ctrl.submit("yes")
    assert wait(lambda: ctrl.client.sent) and "I like this idea" not in ctrl.client.sent[0]
