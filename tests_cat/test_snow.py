import sys

import pytest

from jarvis_cat import actions, snow
from jarvis_cat.actions import parse_action as P


@pytest.mark.parametrize("text", [
    "turn on the snow", "make it snow", "let it snow", "start the snow", "snow on", "start snowing",
    "hey jarvis can you please turn the snow on", "switch on snowy desktop",
    "turn on the snow on my desktop", "launch snowy desktop"])
def test_snow_on_phrasings(text):
    a = P(text)
    assert a and a.kind == "snow" and a.target == "on"


@pytest.mark.parametrize("text", [
    "turn off the snow", "stop the snow", "turn the snow off", "stop snowing",
    "make it stop snowing", "no more snow", "kill the snow", "snow off"])
def test_snow_off_phrasings(text):
    a = P(text)
    assert a and a.kind == "snow" and a.target == "off"


@pytest.mark.parametrize("text", [
    "what is snow", "show me pictures of snow", "how does snow form", "start the car",
    "search for snow tires", "tell me about snowboarding", "open the snow report"])
def test_snow_words_in_other_requests_are_not_the_snow_toggle(text):
    a = P(text)
    assert not (a and a.kind == "snow")


def test_run_routes_to_snow_module(monkeypatch):
    monkeypatch.setattr(snow, "start", lambda: (True, "Let it snow"))
    monkeypatch.setattr(snow, "stop", lambda: (True, "Snow off"))
    assert actions.run(P("turn on the snow")) == (True, "Let it snow")
    assert actions.run(P("turn off the snow")) == (True, "Snow off")


class _FakeSig:
    def __init__(self): self.n = 0
    def emit(self): self.n += 1


class _FakeManager:
    def __init__(self): self.active, self.turn_on, self.turn_off = False, _FakeSig(), _FakeSig()
    def shutdown(self): self.active = False


@pytest.fixture
def mgr():
    m = _FakeManager()
    snow.attach(m)
    yield m
    snow.detach()


def test_start_emits_turn_on(mgr):
    assert snow.start() == (True, "Let it snow") and mgr.turn_on.n == 1


def test_start_when_already_falling_does_nothing(mgr):
    mgr.active = True
    ok, msg = snow.start()
    assert ok and "already" in msg and mgr.turn_on.n == 0


def test_stop_emits_turn_off(mgr):
    mgr.active = True
    assert snow.stop() == (True, "Snow off") and mgr.turn_off.n == 1


def test_stop_when_not_on_is_fine(mgr):
    assert snow.stop() == (True, "The snow wasn't on") and mgr.turn_off.n == 0


def test_without_a_qt_app_it_says_so(monkeypatch):
    snow.detach()
    monkeypatch.setattr(snow, "_ensure", lambda: None)
    assert snow.start()[0] is False and snow.stop()[0] is False
