"""Regression tests for the rebuilt island, the text bar and the clap tuning.

All headless: no Windows, no Tk, no display, no microphone.
"""

import io
import json
import os
import sys
import tempfile
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from jarvis_cat import clap, notch, notch_cards as cards, notch_host, textbar


class FakeProc:
    def __init__(self, stdout=None):
        self.stdout = stdout

    def poll(self):
        return None


def write_cfg(root, **notch_kw):
    with open(os.path.join(root, "jarvis.config.json"), "w", encoding="utf-8") as fh:
        json.dump({"notch": notch_kw}, fh)


class Look(unittest.TestCase):
    def test_radius_follows_height(self):
        self.assertEqual(cards.radius_for(34), 17.0)       # a pill
        self.assertEqual(cards.radius_for(210), 18.0)      # a card
        self.assertTrue(cards.is_pill(34))
        self.assertFalse(cards.is_pill(210))

    def test_grid_tiles_live_inside_the_card(self):
        w, h = 520, 210
        rects = cards.tile_rects(w, h, ["face", "note", "clip", "media", "drop"])
        self.assertEqual(len(rects), 5)
        area = cards.card_rect(w, h)
        for r in rects:
            self.assertGreaterEqual(r["x"], area["x"])
            self.assertLessEqual(r["x"] + r["w"], area["x"] + area["w"])
            self.assertGreaterEqual(r["y"], area["y"])
            self.assertLessEqual(r["y"] + r["h"], area["y"] + area["h"])

    def test_hit_test_never_returns_a_tile_outside_the_card(self):
        rects = cards.tile_rects(520, 210, ["note", "clip", "media", "drop"])
        self.assertIsNone(cards.hit_test(1, 1, rects))     # the header, not a tile
        r = rects[2]
        self.assertEqual(cards.hit_test(r["x"] + 3, r["y"] + 3, rects), "media")

    def test_peek_is_a_pill_with_no_tiles(self):
        self.assertEqual(cards.tile_rects(300, 34, ["note", "clip"]), [])

    def test_three_columns_not_one_row(self):
        rects = cards.tile_rects(520, 210, ["note", "clip", "media", "drop"])
        rows = {r["y"] for r in rects}
        self.assertEqual(len(rows), 2)                     # 4 tiles over 3 columns


class States(unittest.TestCase):
    def test_child_lines_parse(self):
        self.assertEqual(notch_host.parse_state("shown\n"), notch_host.SHOWN)
        self.assertEqual(notch_host.parse_state("peek"), notch_host.PEEK)
        self.assertEqual(notch_host.parse_state("hidden"), notch_host.HIDDEN)

    def test_unknown_lines_are_ignored(self):
        self.assertIsNone(notch_host.parse_state("reject something"))
        self.assertIsNone(notch_host.parse_state(""))

    def test_visible_follows_the_child_not_a_timer(self):
        root = tempfile.mkdtemp()
        write_cfg(root, enabled=True, autohide=True, autohide_ms=6000)
        host = notch_host.NotchHost(root)
        host.proc = FakeProc()
        host._apply(notch_host.SHOWN)
        self.assertTrue(host.visible())
        host._apply(notch_host.HIDDEN)
        self.assertFalse(host.visible())

    def test_retry_happens_once_when_the_child_never_answers(self):
        root = tempfile.mkdtemp()
        host = notch_host.NotchHost(root)
        host.proc = FakeProc()
        spawns = []
        host._spawn = lambda: spawns.append(1) or False
        old = notch_host.ECHO_WAIT
        notch_host.ECHO_WAIT = 0.05
        try:
            host._expect(tries=2)
            for _ in range(30):
                if spawns:
                    break
                time.sleep(0.02)
        finally:
            notch_host.ECHO_WAIT = old
        self.assertEqual(len(spawns), 1)


class Menu(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        write_cfg(self.root, enabled=True, peek_ms=10, autohide=True, autohide_ms=6000)
        self.host = notch_host.NotchHost(self.root)
        self.host.proc = FakeProc()
        self.sent = []
        self.host.send = lambda line: self.sent.append(line)

    def test_hiding_does_not_write_enabled_false(self):
        self.host._apply(notch_host.SHOWN)
        self.assertTrue(self.host.menu_action())
        self.assertTrue(notch.is_enabled(self.root))
        self.assertEqual(self.host.menu_label(), "Show the notch")
        self.assertIn("hide", self.sent)

    def test_label_follows_the_island(self):
        self.assertEqual(self.host.menu_label(), "Show the notch")
        self.host._apply(notch_host.PEEK)
        self.assertEqual(self.host.menu_label(), "Hide the notch")


class Bar(unittest.TestCase):
    def test_geometry_is_420_by_52_and_centred(self):
        g = textbar.geometry(1920, 1080)
        self.assertEqual(g["w"], textbar.WIDTH)
        self.assertEqual(g["h"], textbar.HEIGHT)
        self.assertEqual(textbar.WIDTH, 420)
        self.assertEqual(textbar.HEIGHT, 52)
        self.assertEqual(g["x"], (1920 - textbar.WIDTH) // 2)
        self.assertGreater(g["y"], 0)

    def test_entry_sits_between_the_glyph_and_the_keycap(self):
        r = textbar.entry_rect(textbar.WIDTH)
        self.assertGreater(r["x"], textbar.PAD + textbar.GLYPH)
        self.assertLess(r["x"] + r["w"], textbar.WIDTH - textbar.PAD)

    def test_submit_line_reaches_the_callback(self):
        got = []
        host = textbar.TextBarHost(os.getcwd(), on_submit=got.append)
        host.proc = FakeProc(io.StringIO("shown\nsubmit ask jarvis hello\n"))
        host._read(host.proc)
        self.assertEqual(got, ["ask jarvis hello"])
        self.assertTrue(host._shown)


class ClapTuning(unittest.TestCase):
    def test_a_single_block_burst_is_a_click_not_a_clap(self):
        det = clap.ClapDetector(profile={})
        det._pre_rms = 0.0
        det._state = "track"
        block = np.ones(clap.BLOCK, dtype="float32") * 0.4
        det._window = [block] + [np.zeros(clap.BLOCK, dtype="float32")] * (clap.EVAL_BLOCKS - 1)
        self.assertFalse(det._judge(10.0))

    def test_pair_limits_are_tighter(self):
        det = clap.ClapDetector(profile={})
        self.assertEqual(det.peak_match, 1.5)
        self.assertEqual(det.min_loud_blocks, 2)
        self.assertEqual(det.max_gap, 0.45)
        self.assertEqual(det.min_gap, 0.16)

    def test_two_claps_of_similar_loudness_still_pair(self):
        det = clap.ClapDetector(profile={})
        self.assertFalse(det._register(1.0, 1.05, 0.10))
        self.assertTrue(det._register(1.4, 1.45, 0.15))


if __name__ == "__main__":
    unittest.main()
