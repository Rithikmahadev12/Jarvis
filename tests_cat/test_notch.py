"""Headless tests for the notch: geometry, slide, tiles, toggle. No display."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from jarvis_cat import notch as notch_mod
from jarvis_cat import notch_cards as cards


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
        self.assertEqual(cfg["notch"]["tiles"], ["note", "clip", "media", "drop"])
        self.assertIn("peek_ms", cfg["notch"])


class Model(unittest.TestCase):
    def test_wake_and_dismiss_move_the_state(self):
        m = notch_mod.IslandState()
        self.assertEqual(m.show(notch_mod.PEEK), notch_mod.PEEK)
        self.assertEqual(m.show(notch_mod.OPEN, "clip"), notch_mod.OPEN)
        self.assertEqual(m.tile, "clip")
        self.assertEqual(m.hide(), notch_mod.HIDDEN)


if __name__ == "__main__":
    unittest.main()
