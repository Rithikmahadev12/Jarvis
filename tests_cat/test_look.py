from jarvis_cat.controller import look_command


def test_look_commands():
    assert look_command("show the cat") is True
    assert look_command("Hey Jarvis, cat mode") is True
    assert look_command("hide the cat.") is False
    assert look_command("turn off cat mode") is False
    assert look_command("show me pictures of a cat") is None
    assert look_command("what do cats eat") is None
