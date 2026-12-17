from jarvis_cat.pilot import parse


def test_parse():
    assert parse("teach me how to crop a photo") == "guide"
    assert parse("Hey Jarvis, how do I turn on dark mode") == "guide"
    assert parse("click the blue button") == "act"
    assert parse("open discord and find my chat with sam") == "act"
    assert parse("stop") == "stop"
    assert parse("open youtube") is None
    assert parse("what's the weather") is None


def test_fallback_only_when_broken():
    from jarvis_cat.pilot import can_fall_back
    assert can_fall_back("HTTP 429 rate limit", 0, False)
    assert not can_fall_back("blocked for SAFETY", 0, False)
    assert not can_fall_back("HTTP 500", 2, False)
    assert not can_fall_back("user said stop", 0, True)


def test_refusal_goes_to_sandbox():
    from jarvis_cat.pilot import refused
    assert refused("I can't do that, I don't have access to your screen.", 0)
    assert refused("I'm unable to click that button.", 0)
    assert refused("As an AI, I cannot click on your computer.", 0)
    assert refused("I'm not allowed to open that.", 0)
    # it did something, so it is a real answer, not a refusal
    assert not refused("I can't find it, so I opened Discord for you.", 3)
    assert not refused("Done, opened Discord.", 4)
    assert not refused("The button is blue, at the top left.", 0)


def test_load_env(tmp_path, monkeypatch):
    from jarvis_cat.pilot import load_env
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text('GEMINI_API_KEY="abc"\n', encoding="utf-8")
    load_env([env])
    import os
    assert os.environ["GEMINI_API_KEY"] == "abc"
    monkeypatch.delenv("GEMINI_API_KEY")
