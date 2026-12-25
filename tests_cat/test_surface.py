"""Tests for the antialiased surface, the top-flush island shape and the text bar.

Headless: no Windows, no Tk, no display. The windows are driven through a fake
canvas so the draw path — the bit that used to delete the input widget — is
exercised for real.
"""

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


class FakeCanvas:
    """Enough of tk.Canvas to run the draw path and see what survived it."""

    def __init__(self, w=620, h=64):
        self.w = w
        self.h = h
        self.items = []
        self._next = 0

    def _add(self, kind, tags=None, **kw):
        self._next += 1
        self.items.append({"id": self._next, "kind": kind, "tags": tags or (), **kw})
        return self._next

    def create_image(self, *a, **kw):
        return self._add("image", **{k: v for k, v in kw.items() if k in ("tags", "image")})

    def create_oval(self, *a, **kw):
        return self._add("oval", **{k: v for k, v in kw.items() if k in ("tags",)})

    def create_text(self, *a, **kw):
        return self._add("text", **{k: v for k, v in kw.items() if k in ("tags", "text")})

    def create_polygon(self, *a, **kw):
        return self._add("polygon", **kw)

    def create_rectangle(self, *a, **kw):
        return self._add("rectangle", **kw)

    def create_line(self, *a, **kw):
        return self._add("line", **kw)

    def delete(self, tag):
        if tag == "all":
            self.items = []
            return
        self.items = [i for i in self.items if tag not in i["tags"]]

    def coords(self, item, x, y):
        for i in self.items:
            if i["id"] == item:
                i["x"], i["y"] = x, y

    def itemconfigure(self, item, **kw):
        for i in self.items:
            if i["id"] == item:
                i.update(kw)

    def tag_raise(self, item):
        pass

    def winfo_width(self):
        return self.w

    def winfo_height(self):
        return self.h


class FakeWin:
    def __init__(self, w=620, h=64):
        self._w, self._h = w, h

    def winfo_width(self):
        return self._w

    def winfo_height(self):
        return self._h

    def winfo_screenwidth(self):
        return 1920

    def winfo_screenheight(self):
        return 1080

    def update_idletasks(self):
        pass

    def state(self):
        return "normal"

    def geometry(self, _spec=None):
        return ""


class Dpi(unittest.TestCase):
    def test_no_op_elsewhere(self):
        self.assertIsInstance(surface.enable_dpi_awareness(), bool)
        self.assertEqual(surface.scale_factor(), 1.0)

    def test_scale_is_clamped(self):
        self.assertGreaterEqual(surface.scale_factor(default=1.0), 1.0)

    def test_geometry_scales_with_the_display(self):
        self.assertEqual(notch.size_for(1920, "peek", 1.0)[1], 34)
        self.assertEqual(notch.size_for(1920, "peek", 1.5)[1], 51)
        g = notch.geometry(1920, 1080, "open", 1.0, None, 1.5)
        self.assertEqual(g["h"], int(round(notch._OPEN_H * 1.5)))


class Shape(unittest.TestCase):
    def test_top_corners_are_square_and_the_bottom_is_round(self):
        tl, tr, br, bl = cards.shape_radii(34, 1.0)
        self.assertEqual((tl, tr), (0.0, 0.0))
        self.assertEqual(br, 17.0)          # half the height on a peek pill
        self.assertEqual(bl, 17.0)

    def test_open_card_bottom_is_gentler_than_half(self):
        tl, tr, br, bl = cards.shape_radii(210, 1.0)
        self.assertEqual((tl, tr), (0.0, 0.0))
        self.assertLess(br, 105.0)
        self.assertGreater(br, 0.0)

    @unittest.skipUnless(HAS_PIL, "Pillow not installed")
    def test_the_corner_is_transparent_and_the_middle_is_not(self):
        img = surface.shape_image(620, 64, (12, 12, 12, 12), textbar.SURFACE)
        self.assertEqual(img.size, (620, 64))
        corner = img.getpixel((0, 0))
        middle = img.getpixel((310, 32))
        self.assertNotEqual(corner, middle)
        self.assertEqual(corner, (1, 2, 3))          # the transparent key
        self.assertEqual(middle, (17, 17, 19))       # the surface colour

    @unittest.skipUnless(HAS_PIL, "Pillow not installed")
    def test_a_square_top_edge_has_colour_at_the_top_corners(self):
        img = surface.shape_image(300, 210, cards.shape_radii(210, 1.0), cards.SURFACE)
        self.assertNotEqual(img.getpixel((0, 0)), (1, 2, 3))    # flush with the edge
        self.assertEqual(img.getpixel((299, 209)), (1, 2, 3))   # the round bottom corner

    @unittest.skipUnless(HAS_PIL, "Pillow not installed")
    def test_bitmaps_are_cached(self):
        surface.clear_cache()
        img = surface.shape_image(200, 40, (10, 10, 10, 10), "#ffffff")
        self.assertIs(surface.shape_image(200, 40, (10, 10, 10, 10), "#ffffff"), img)


class BarDraw(unittest.TestCase):
    def setUp(self):
        self.bar = textbar.TextBarWindow()
        self.bar._scale = 1.0
        self.bar._canvas = FakeCanvas()
        self.bar._win = FakeWin()

    def test_a_redraw_keeps_the_input_window(self):
        item = self.bar._canvas._add("window", tags=("entry",))
        self.bar._entry_item = item
        idents = [i["id"] for i in self.bar._canvas.items]
        self.bar._draw()
        self.bar._draw()
        self.assertIn(item, [i["id"] for i in self.bar._canvas.items])

    def test_the_reply_row_grows_the_bar(self):
        self.assertEqual(self.bar._body_height(), textbar.HEIGHT)
        self.bar.set_reply("on it — one moment")
        self.assertEqual(self.bar._body_height(), textbar.HEIGHT + textbar.REPLY_H)

    def test_geometry_at_half_again_uses_real_pixels(self):
        g = textbar.geometry(1920, 1080, textbar.HEIGHT, 1.5)
        self.assertEqual(g["w"], int(round(textbar.WIDTH * 1.5)))
        self.assertEqual(g["h"], int(round(textbar.HEIGHT * 1.5)))
        self.assertEqual(g["x"], (1920 - g["w"]) // 2)

    def test_keycap_is_on_the_right(self):
        cap = textbar.keycap_rect(620)
        self.assertLess(cap["x"], 620)
        self.assertGreater(cap["x"], 620 - 80)

    def test_there_is_no_delete_all_in_the_draw_path(self):
        import inspect
        src = inspect.getsource(textbar.TextBarWindow._draw)
        self.assertIn('c.delete("body")', src)
        self.assertNotIn('c.delete("all")', src)


if __name__ == "__main__":
    unittest.main()
