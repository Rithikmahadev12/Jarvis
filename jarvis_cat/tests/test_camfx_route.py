"""What the effects phrases must and must not be. Pure stdlib: no Qt, no camera."""

import unittest

from jarvis_cat.camfx import route

KNOWN = ("endgame_snap", "thermal_hunt", "balloon_float")


def read(text, **kw):
    kw.setdefault("known", KNOWN)
    return route.read(text, **kw)


class TestSnap(unittest.TestCase):
    def test_a_bare_snap_is_a_snap_whether_or_not_the_mode_runs(self):
        for said in ("snap", "Snap.", "snap now", "snap please", "snap my fingers",
                     "hey jarvis, snap", "jarvis snap", "hey jarvis snap now"):
            for running in (False, True):
                cmd = read(said, running=running)
                self.assertIsNotNone(cmd, said)
                self.assertEqual(cmd.kind, route.SNAP, said)

    def test_counts_are_uses_not_snaps(self):
        for said, n in (("for the next 2 snaps", 2), ("for the next two snaps", 2),
                        ("hey jarvis, for the next three snaps", 3), ("two more snaps", 2)):
            cmd = read(said)
            self.assertIsNotNone(cmd, said)
            self.assertEqual((cmd.kind, cmd.count), (route.USES, n), said)

    def test_a_sentence_about_snapping_is_not_a_command(self):
        self.assertIsNone(read("how do i snap my fingers in teams"))
        self.assertIsNone(read("open snapchat"))
        self.assertIsNone(read("what's the weather"))


class TestStopAndStart(unittest.TestCase):
    def test_stop_phrases(self):
        for said in ("stop camera effects", "camera effects off", "stop the effects",
                     "turn off the camera effects", "hey jarvis, stop camera effects"):
            cmd = read(said)
            self.assertIsNotNone(cmd, said)
            self.assertEqual(cmd.kind, route.STOP, said)

    def test_start_phrases(self):
        for said in ("start camera effects", "camera effects on", "start the effects camera",
                     "effects camera", "camera effects"):
            cmd = read(said)
            self.assertIsNotNone(cmd, said)
            self.assertEqual(cmd.kind, route.START, said)

    def test_stop_wins_over_start(self):
        self.assertEqual(read("stop the camera effects").kind, route.STOP)
        self.assertEqual(read("turn on camera effects").kind, route.START)


class TestEffects(unittest.TestCase):
    def test_make_carries_the_description(self):
        cmd = read("make an effect where i turn into a balloon")
        self.assertEqual(cmd.kind, route.MAKE)
        self.assertIn("balloon", cmd.value)

    def test_use_knows_the_catalogue_and_the_iron_man_alias(self):
        self.assertEqual(read("use iron man").kind, route.USE)
        self.assertEqual(read("use thermal hunt").kind, route.USE)
        self.assertEqual(read("use thermal_hunt").year if False else read("use thermal_hunt").kind, route.USE)

    def test_use_leaves_ordinary_chatter_alone_when_off(self):
        self.assertIsNone(read("play music"))
        self.assertIsNone(read("run the tests"))
        self.assertEqual(read("play music", running=True).kind, route.USE)

    def test_go_and_discard_need_a_preview(self):
        self.assertIsNone(read("go live"))
        self.assertIsNone(read("discard"))
        self.assertEqual(read("go live", previewing=True).kind, route.GO)
        self.assertEqual(read("discard", previewing=True).kind, route.DISCARD)

    def test_next_effect(self):
        self.assertIsNone(read("next effect"))
        self.assertEqual(read("next effect", running=True).kind, route.NEXT)


if __name__ == "__main__":
    unittest.main()
