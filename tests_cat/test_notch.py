"""Headless tests for the notch: geometry, slide, tiles, toggle. No display."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from jarvis_cat import notch as notch_mod
from jarvis_cat import notch_cards as cards
from jarvis_cat import notch_host


class Geometry(unittest.TestCase):
    def test_hidden_is_zero_size_and_off_the_top(self):
        r = notch_mod.geometry(1920, 1080, notch_mod.HIDDEN, 1.0, notch_mod.HIDDEN)
        self.assertEqual(r["w"], 0)
        self.assertEqual(r["h"], 0)

    def test_peek_sits_at_the_top_and_is_short(self):
        r = notch_mod.geometry(1920, 1080, notch_mod.PEEK)
        self.assertEqual(r["h"], notch_mod._PEEK_H)
        self.assertLessEqual(r["y"], 0)

    def test_open_is_wider_than_peek_and_centred(self):
        o = notch_mod.geometry(1920, 1080, notch_mod.OPEN)
        p = notch_mod.geometry(1920, 1080, notch_mod.PEEK)
        self.assertGreater(o["w"], p["w"])
        centre = o["x"] + o["w"] / 2
        self.assertAlmostEqual(centre, 960, delta=2)
        self.assertEqual(o["h"], notch_mod._OPEN_H)

    def test_sizes_clamp_to_the_screen(self):
        small = notch_mod.geometry(300, 420, notch_mod.OPEN)
        rect = notch_mod.clamp_rect(small, 300, 420)
        self.assertLessEqual(rect["w"], 300)
        self.assertGreaterEqual(rect["x"], 0)
        self.assertLessEqual(rect["x"] + rect["w"], 300)

    def test_slide_frames_interpolate_monotonically(self):
        frames = notch_mod.slide_frames(1920, 1080, notch_mod.HIDDEN, notch_mod.OPEN)
        self.assertEqual(len(frames), 9)
        widths = [f["w"] for f in frames]
        self.assertEqual(widths, sorted(widths))
        self.assertEqual(widths[0], 0)
        self.assertEqual(widths[-1], notch_mod.geometry(1920, 1080, notch_mod.OPEN)["w"])

    def test_screen_round_trip_close_and_back(self):
        out = notch_mod.slide_frames(1920, 1080, notch_mod.OPEN, notch_mod.HIDDEN)
        self.assertLess(out[-1]["w"], out[0]["w"])
        self.assertEqual(out[-1]["h"], 0)


class Tiles(unittest.TestCase):
    def test_tiles_lay_out_inside_the_island(self):
        rects = cards.tile_rects(400, 210, ["note", "clip", "media", "drop"])
        self.assertEqual(len(rects), 4)
        for r in rects:
            self.assertGreaterEqual(r["x"], 0)
            self.assertLessEqual(r["x"] + r["w"], 400)
            self.assertLessEqual(r["y"] + r["h"], 210)

    def test_hit_test_maps_a_point_to_one_tile(self):
        rects = cards.tile_rects(400, 210, ["note", "clip"])
        r = rects[1]
        self.assertEqual(cards.hit_test(r["x"] + 2, r["y"] + 2, rects), "clip")
        self.assertIsNone(cards.hit_test(399, 209, []) or None)

    def test_no_tiles_for_a_collapsed_island(self):
        self.assertEqual(cards.tile_rects(0, 0, ["note"]), [])


class Config(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_default_is_enabled(self):
        self.assertTrue(notch_mod.is_enabled(self.dir))

    def test_toggle_off_persists_and_keeps_other_keys(self):
        path = notch_mod.config_path(self.dir)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"capabilities": {"on": True}, "notch": {"enabled": True}}, fh)
        notch_mod.set_enabled(False, self.dir)
        self.assertFalse(notch_mod.is_enabled(self.dir))
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
        self.assertTrue(cfg["capabilities"]["on"])
        self.assertFalse(cfg["notch"]["enabled"])
        notch_mod.set_enabled(True, self.dir)
        self.assertTrue(notch_mod.is_enabled(self.dir))

    def test_defaults_fill_in_missing_peek_and_tiles(self):
        cfg = notch_mod.load_config(self.dir)
        self.assertEqual(cfg["notch"]["tiles"], ["face", "note", "clip", "media", "drop"])
        self.assertIn("peek_ms", cfg["notch"])


class Model(unittest.TestCase):
    def test_wake_and_dismiss_move_the_state(self):
        m = notch_mod.IslandState()
        self.assertEqual(m.show(notch_mod.PEEK), notch_mod.PEEK)
        self.assertEqual(m.show(notch_mod.OPEN, "clip"), notch_mod.OPEN)
        self.assertEqual(m.tile, "clip")
        self.assertEqual(m.hide(), notch_mod.HIDDEN)


class Dismiss(unittest.TestCase):
    """Esc and a click past the island both take it away; a click on it does not."""

    def setUp(self):
        self.island = notch_mod.geometry(1920, 1080, notch_mod.OPEN)

    def test_a_point_on_the_island_keeps_it(self):
        self.assertTrue(notch_mod.inside(self.island, self.island["x"] + 5, self.island["y"] + 5))
        self.assertFalse(notch_mod.should_dismiss(self.island, 960, 30))

    def test_a_click_below_it_dismisses(self):
        self.assertTrue(notch_mod.should_dismiss(self.island, 960, 900))

    def test_a_click_beside_it_dismisses(self):
        self.assertTrue(notch_mod.should_dismiss(self.island, 5, 20))

    def test_a_collapsed_island_dismisses_anywhere(self):
        self.assertTrue(notch_mod.should_dismiss({"x": 0, "y": 0, "w": 0, "h": 0}, 0, 0))
        self.assertTrue(notch_mod.should_dismiss(None, 0, 0))


class Commands(unittest.TestCase):
    def test_saying_turn_off_takes_it_away(self):
        for words in ("turn off the notch", "hey jarvis turn off the notch", "hide your notch",
                      "Jarvis, disable notch mode.", "close the notch"):
            self.assertIs(notch_mod.parse_command(words), False, words)

    def test_saying_turn_on_brings_it_back(self):
        for words in ("turn on the notch", "hey jarvis show the notch", "enable notch mode",
                      "bring back the notch"):
            self.assertIs(notch_mod.parse_command(words), True, words)

    def test_other_sentences_are_left_alone(self):
        for words in ("", "show the cat", "turn off the lights", "what is on my screen"):
            self.assertIsNone(notch_mod.parse_command(words), words)


class Host(unittest.TestCase):
    """The Qt side only owns a pipe, so it can be driven without a display."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.host = notch_host.NotchHost(self.dir)

    def tearDown(self):
        self.host.stop()

    def test_sending_with_no_process_is_safe(self):
        self.host.send("show")
        self.assertIsNone(self.host.proc)

    def test_switching_it_off_lands_in_the_config(self):
        self.host.set_enabled(False)
        self.assertFalse(notch_mod.is_enabled(self.dir))
        self.assertTrue(self.host.toggle())

    def test_wake_does_nothing_while_it_is_switched_off(self):
        notch_mod.set_enabled(False, self.dir)
        self.host.wake()
        self.assertFalse(self.host.enabled())


class Autohide(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_autohide_is_on_and_has_a_delay(self):
        cfg = notch_mod.load_config(self.dir)["notch"]
        self.assertTrue(cfg["autohide"])
        self.assertGreaterEqual(cfg["autohide_ms"], 1500)


if __name__ == "__main__":
    unittest.main()
