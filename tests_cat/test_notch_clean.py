"""Headless tests for the clean-up: opaque tile corners, clipped text, a taller card."""

import inspect
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from jarvis_cat import notch, notch_cards as cards, surface, textbar

try:
    from PIL import Image  # noqa: F401
    HAS_PIL = True
except Exception:
    HAS_PIL = False

KEY = (1, 2, 3)                 # surface.KEY #010203
SURFACE_RGB = (11, 11, 13)      # cards.SURFACE #0b0b0d


class FakeCanvas:
    def __init__(self):
        self.texts = []

    def create_text(self, x, y, **kw):
        self.texts.append({"x": x, "y": y, **kw})
        return len(self.texts)


class Keying(unittest.TestCase):
    @unittest.skipUnless(HAS_PIL, "Pillow not installed")
    def test_a_tile_corner_flattens_onto_the_card_not_the_key(self):
        img = surface.shape_image(120, 60, (12, 12, 12, 12), cards.CARD, key=cards.SURFACE)
        self.assertEqual(img.getpixel((0, 0)), SURFACE_RGB)
        self.assertNotEqual(img.getpixel((0, 0)), KEY)

    @unittest.skipUnless(HAS_PIL, "Pillow not installed")
    def test_the_outer_card_still_keys_out(self):
        img = surface.shape_image(300, 268, cards.shape_radii(268, 1.0), cards.SURFACE)
        self.assertEqual(img.getpixel((299, 267)), KEY)          # the round bottom corner
        self.assertEqual(img.getpixel((0, 0)), SURFACE_RGB)      # the square top corner

    def test_render_asks_for_the_surface_key_on_tiles(self):
        src = inspect.getsource(cards.render)
        self.assertIn(", None, SURFACE)", src)                   # _round_rect(..., key=SURFACE)

    def test_the_open_card_bottom_curve_is_small(self):
        _tl, _tr, br, bl = cards.shape_radii(notch._OPEN_H, 1.0)
        self.assertLessEqual(br, cards.CARD_RADIUS + 0.01)
        self.assertEqual(br, bl)


class Fitting(unittest.TestCase):
    def test_a_long_line_is_clipped_with_an_ellipsis(self):
        out = cards.clip_text("x" * 200, 120, 8, 1.0)
        self.assertTrue(out.endswith("…"))
        self.assertLessEqual(len(out), 30)

    def test_a_short_line_is_untouched(self):
        self.assertEqual(cards.clip_text("nothing playing", 300, 8), "nothing playing")

    def test_rows_never_draw_past_the_cell(self):
        c = FakeCanvas()
        rect = {"name": "media", "x": 10, "y": 100, "w": 180, "h": 95}
        rows = [("a line", cards.MUTED, 8)] * 8
        cards._draw_rows(c, rect, rows, 1.0)
        self.assertTrue(c.texts)
        for t in c.texts:
            self.assertLessEqual(t["y"], rect["y"] + rect["h"])

    def test_media_controls_are_their_own_line(self):
        m = notch.IslandState()
        m.media = {"title": "Some song", "artist": "Someone"}
        rows = cards._tile_lines("media", m, 160, 1.0)
        self.assertEqual(rows[-1][0], "prev  play  next")
        self.assertEqual(rows[0][0][:9], "Some song")

    def test_a_tile_line_is_clipped_to_the_cell_width(self):
        m = notch.IslandState()
        m.note = "y" * 400
        rows = cards._tile_lines("note", m, 100, 1.0)
        self.assertTrue(rows[0][0].endswith("…"))


class Height(unittest.TestCase):
    def test_the_open_card_fits_two_rows_plus_the_header(self):
        self.assertEqual(notch._OPEN_H, 268)
        rects = cards.tile_rects(520, notch._OPEN_H, ["face", "note", "clip", "media"])
        self.assertEqual(len(rects), 4)
        area = cards.card_rect(520, notch._OPEN_H)
        for r in rects:
            self.assertLessEqual(r["y"] + r["h"], area["y"] + area["h"])
        # two rows, and the second row's bottom clears the curve by a margin
        self.assertGreaterEqual(rects[3]["h"], cards.MIN_CELL_H)
        self.assertEqual(rects[3]["y"], rects[0]["y"] + rects[0]["h"] + cards.GAP)

    def test_the_grid_is_three_columns_of_two(self):
        rects = cards.tile_rects(520, notch._OPEN_H, ["face", "note", "clip", "media"])
        self.assertEqual([r["name"] for r in rects], ["face", "note", "clip", "media"])
        self.assertEqual(rects[0]["y"], rects[2]["y"])
        self.assertGreater(rects[3]["y"], rects[2]["y"])


class BarSize(unittest.TestCase):
    def test_the_bar_is_the_smaller_one(self):
        self.assertEqual((textbar.WIDTH, textbar.HEIGHT), (420, 52))
        self.assertEqual(textbar.REPLY_H, 34)

    def test_at_a_hundred_and_fifty_percent_it_is_630_by_78(self):
        g = textbar.geometry(1920, 1080, textbar.HEIGHT, 1.5)
        self.assertEqual((g["w"], g["h"]), (630, 78))

    def test_the_input_still_fits_inside(self):
        r = textbar.entry_rect(textbar.WIDTH)
        self.assertGreater(r["w"], 200)
        self.assertLess(r["x"] + r["w"], textbar.WIDTH - textbar.PAD)


if __name__ == "__main__":
    unittest.main()
