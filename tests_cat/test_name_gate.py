from jarvis_cat import config, pilot


def test_computer_control_uses_gemini_live_then_inferway():
    specs = pilot.provider_specs(config.DEFAULTS["hands"])
    assert specs[0].startswith("gemini-live:") and specs[1].startswith("inferway:")


def test_open_mic_answers_only_to_its_name():
    from types import SimpleNamespace

    from jarvis_cat.controller import Controller

    heard = []
    ctrl = SimpleNamespace(_stt_handsfree=True, session=SimpleNamespace(active=True),
                           turn_over=lambda: None, show_cat=lambda: None,
                           submit=lambda text, spoken: heard.append(text))
    Controller.on_transcript(ctrl, "santa is robbing your house")
    assert heard == []
    Controller.on_transcript(ctrl, "jarvis what time is it")
    assert len(heard) == 1
