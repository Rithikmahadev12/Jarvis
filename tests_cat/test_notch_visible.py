"""Regression tests: is the notch on screen, what the menu says, and the MicListener tap.

All headless: no Windows, no Tk, no subprocess, no microphone.
"""

import json
import os
import sys
import tempfile
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from jarvis_cat import config
from jarvis_cat import notch_host
from jarvis_cat import voice


class FakeProc:
    def poll(self):
        return None


class DeadProc:
    def poll(self):
        return 1


class FakeHost(notch_host.NotchHost):
    """A host whose child is pretend: nothing is spawned and every line is kept."""

    def __init__(self, root):
        super().__init__(root)
        self.sent = []
        self.proc = FakeProc()

    def _spawn(self):
        return True

    def _expect(self, tries=2):
        return None                      # no child to answer in a test

    def send(self, line):
        self.sent.append(line)


def write_cfg(root, **notch):
    with open(os.path.join(root, "jarvis.config.json"), "w", encoding="utf-8") as fh:
        json.dump({"notch": notch}, fh)


class Visibility(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        write_cfg(self.root, enabled=True, peek_ms=10, autohide=True, autohide_ms=50)
        self.host = FakeHost(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_not_visible_before_anything_is_shown(self):
        self.assertFalse(self.host.visible())

    def test_wake_shows_it(self):
        self.host.wake()
        self.assertIn("show", self.host.sent)
        self.assertTrue(self.host.visible())

    def test_open_shows_it(self):
        self.host.open()
        self.assertIn("open", self.host.sent)
        self.assertTrue(self.host.visible())

    def test_dismiss_hides_it(self):
        self.host.wake()
        self.host.dismiss()
        self.assertIn("hide", self.host.sent)
        self.assertFalse(self.host.visible())

    def test_autohide_expires_it(self):
        self.host.wake()
        self.host._shown_until = time.monotonic() - 0.1
        self.assertFalse(self.host.visible())

    def test_autohide_off_stays_visible(self):
        write_cfg(self.root, enabled=True, autohide=False)
        self.host.wake()
        self.assertTrue(self.host.visible())

    def test_dead_child_is_not_visible(self):
        self.host.wake()
        self.host.proc = DeadProc()
        self.assertFalse(self.host.visible())

    def test_disabled_host_does_not_show(self):
        self.host.set_enabled(False)
        self.host.wake()
        self.assertFalse(self.host.visible())


class MenuLabel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        write_cfg(self.root, enabled=True, peek_ms=10, autohide=True, autohide_ms=600)
        self.host = FakeHost(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_armed_but_not_shown_says_show(self):
        self.assertEqual(self.host.menu_label(), "Show the notch")

    def test_visible_says_hide(self):
        self.host.wake()
        self.assertEqual(self.host.menu_label(), "Hide the notch")

    def test_disabled_says_turn_on(self):
        self.host.set_enabled(False)
        self.assertEqual(self.host.menu_label(), "Turn the notch on")

    def test_action_shows_when_armed_but_hidden(self):
        self.assertTrue(self.host.menu_action())
        self.assertIn("show", self.host.sent)
        self.assertEqual(self.host.menu_label(), "Hide the notch")

    def test_action_hides_when_visible(self):
        self.host.wake()
        self.assertTrue(self.host.menu_action())
        self.assertIn("hide", self.host.sent)
        self.assertTrue(self.host.enabled(), "hiding must not disarm the notch")
        self.assertEqual(self.host.menu_label(), "Show the notch")

    def test_action_turns_on_when_disabled(self):
        self.host.set_enabled(False)
        self.assertFalse(self.host.visible())
        self.assertTrue(self.host.menu_action())
        self.assertIn("show", self.host.sent)


class MicTap(unittest.TestCase):
    def test_tap_fires_once_per_block(self):
        seen = []
        ml = voice.MicListener(lambda: None, lambda m: None)
        ml.tap = lambda block, now: seen.append(block.shape[0])
        ml.start()                   # no sounddevice here; the wrapper is bound anyway
        block = np.zeros((160, 1), dtype="float32")
        ml._inner._audio(block, 160, None, None)
        self.assertEqual(seen, [160])
        ml._inner._audio(block, 160, None, None)
        self.assertEqual(len(seen), 2)

    def test_the_detector_still_gets_the_audio(self):
        ml = voice.MicListener(lambda: None, lambda m: None)
        ml.start()
        seen = []
        ml._inner._det.feed = lambda block, now: seen.append(block.shape[0]) or False
        ml._inner._audio(np.zeros((160, 1), dtype="float32"), 160, None, None)
        self.assertEqual(seen, [160])

    def test_a_broken_tap_does_not_stop_the_audio(self):
        def boom(_block, _now):
            raise RuntimeError("tap blew up")
        ml = voice.MicListener(lambda: None, lambda m: None)
        ml.tap = boom
        ml.start()
        seen = []
        ml._inner._det.feed = lambda block, now: seen.append(block.shape[0]) or False
        ml._inner._audio(np.zeros((160, 1), dtype="float32"), 160, None, None)
        self.assertEqual(seen, [160])

    def test_starting_twice_does_not_recurse(self):
        ml = voice.MicListener(lambda: None, lambda m: None)
        ml.start()
        ml.start()
        seen = []
        ml.tap = lambda block, now: seen.append(1)
        ml._inner._audio(np.zeros((160, 1), dtype="float32"), 160, None, None)
        self.assertEqual(seen, [1])


class Claps(unittest.TestCase):
    def test_two_clicks_five_times_apart_no_longer_pair(self):
        from jarvis_cat.clap import ClapDetector
        det = ClapDetector(profile={})
        self.assertFalse(det._register(1.0, 1.05, 0.1))
        self.assertFalse(det._register(1.2, 1.25, 0.5))

    def test_two_claps_of_similar_loudness_still_pair(self):
        from jarvis_cat.clap import ClapDetector
        det = ClapDetector(profile={})
        self.assertFalse(det._register(1.0, 1.05, 0.10))
        self.assertTrue(det._register(1.2, 1.25, 0.15))


class Defaults(unittest.TestCase):
    def test_wake_threshold_default_is_openwakewords_range(self):
        self.assertEqual(config.DEFAULTS["wake_word"]["threshold"], 0.5)


if __name__ == "__main__":
    unittest.main()
