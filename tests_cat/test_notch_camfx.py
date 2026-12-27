"""A camera-effects command typed in the island must not reach the server."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from jarvis_cat.controller import Controller  # noqa: E402


def fake():
    sent = []
    me = SimpleNamespace(_camfx=None, _camfx_known=lambda: (), sent=sent,
                         bridge=SimpleNamespace(notch_task=SimpleNamespace(emit=lambda *a: sent.append(a))))
    return me


@pytest.mark.parametrize("text", ["hey jarvis, snap", "snap", "Jarvis snap", "start camera effects"])
def test_command_stays_local(text):
    me = fake()
    assert Controller._notch_camfx(me, text)
    assert me.sent[0][1] == "camfx"


@pytest.mark.parametrize("text", ["stop", "cancel", "what is a snap election", "hey jarvis, what's the weather"])
def test_chat_is_left_alone(text):
    me = fake()
    assert Controller._notch_camfx(me, text) == ""
    assert not me.sent


def test_hiding_the_cat_leaves_the_notch_up():
    from unittest.mock import MagicMock
    me = MagicMock()
    me.cfg = {}
    Controller.hide_cat(me)
    me.pet.dismiss.assert_called_once()
    me.notch.dismiss.assert_not_called()
