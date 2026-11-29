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


def pitch(name="Pet Photo Prints"):
    return (f"Name: {name}\nWhat it is: Prints of customers' pets.\nWho pays and why: Pet owners, as gifts.\n"
            "Start-up cost: $12 for one sample.\nThe first 3 steps you will do yourself: 1) mock-ups 2) listing 3) outreach\n"
            "Realistic first month: $0 to $80. Risk: slow shipping.")


def buttons(ctrl):
    return {b[0]: b[1] for b in ctrl.current["buttons"]}


def test_pitch_then_yes_builds_with_the_idea_and_the_rails():
    ctrl = make()
    ctrl.client.chat = lambda msg, screen="": (ctrl.client.sent.append(msg), pitch())[1]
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
    replies = iter([pitch("Idea One"), pitch("Idea Two"), "ok"])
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
    ctrl.client.chat = lambda msg, screen="": (ctrl.client.sent.append(msg), pitch("Idea One"))[1]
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


def test_a_real_pitch_is_recognised_and_chatter_is_not():
    assert ideas.looks_like_pitch(pitch())
    assert ideas.looks_like_pitch(pitch().replace("Name:", "**Name:**").replace("What it is:", "**What it is:**"))
    for t in ("That's a real achievement, Sir. Not the participation kind, the actual kind. Well done.", "",
              "Name: Pet Photo Prints\nWho pays: owners", "Name:\n" + pitch().split("\n", 1)[1]):
        assert not ideas.looks_like_pitch(t), t


def test_off_topic_answer_is_retried_once_with_the_strict_prompt_then_shown_as_a_pitch():
    ctrl = make()
    replies = iter(["That's a real achievement, Sir. Well done.", pitch()])
    ctrl.client.chat = lambda msg, screen="": (ctrl.client.sent.append(msg), next(replies))[1]
    ctrl.submit("find more ways for me to earn money")
    assert wait(lambda: ctrl.current and ctrl.current["title"] == "Business idea")
    assert len(ctrl.client.sent) == 2 and "was not a pitch" in ctrl.client.sent[1] and "was not a pitch" not in ctrl.client.sent[0]
    assert "Build it" in buttons(ctrl) and ctrl.pending_idea.startswith("Name: Pet Photo Prints")


def test_two_off_topic_answers_give_no_build_button_and_show_what_jarvis_said():
    ctrl = make()
    ctrl.client.chat = lambda msg, screen="": (ctrl.client.sent.append(msg), "That's a real achievement, Sir. Well done.")[1]
    ctrl.start_conversation()
    ctrl.on_transcript("find more ways for me to earn money")
    assert wait(lambda: ctrl.current and ctrl.current["title"] == "No idea came back")
    assert len(ctrl.client.sent) == 2 and ctrl.pending_idea == ""
    assert "Build it" not in buttons(ctrl) and "real achievement" in ctrl.current["body"]
    assert any("didn't come back with an idea" in s for s in ctrl.speaker.said)
    n = len(ctrl.client.sent)
    ctrl.submit("yes")                                   # nothing pending, so this is an ordinary message
    assert wait(lambda: len(ctrl.client.sent) == n + 1) and "I like this idea" not in ctrl.client.sent[-1]


def test_no_idea_card_shows_which_server_route_answered():
    ctrl = make()
    ctrl.client.last_route = "action=TOOL intent=earn reply=empty"
    ctrl.client.chat = lambda msg, screen="": "Done."
    ctrl.submit("find more ways for me to earn money")
    assert wait(lambda: ctrl.current and ctrl.current["title"] == "No idea came back")
    assert "[server route: action=TOOL intent=earn reply=empty]" in ctrl.current["body"]
