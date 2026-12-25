"""Headless tests for the wake word: model loading, scoring, and why it was silent."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from jarvis_cat import config, wake


class FakeModel:
    def __init__(self, score=0.0, boom=False):
        self.score, self.boom, self.resets = score, boom, 0

    def predict(self, pcm):
        if self.boom:
            raise RuntimeError("bad chunk")
        return {"hey_jarvis": self.score}

    def reset(self):
        self.resets += 1


class Loading(unittest.TestCase):
    def test_a_bundled_file_is_tried_before_the_name(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "hey_jarvis_v0.1.onnx").write_bytes(b"x")
            old = wake.model_dir
            wake.model_dir = lambda: Path(d)
            try:
                cands = wake.candidates()
            finally:
                wake.model_dir = old
        self.assertTrue(cands[0].endswith("hey_jarvis_v0.1.onnx"))
        self.assertIn("hey_jarvis_v0.1", cands)

    def test_the_name_is_still_tried_when_no_file_is_bundled(self):
        old = wake.model_dir
        wake.model_dir = lambda: None
        try:
            cands = wake.candidates()
        finally:
            wake.model_dir = old
        self.assertEqual(cands[:2], ["hey_jarvis_v0.1", "hey_jarvis"])

    def test_a_failed_load_keeps_the_exact_error(self):
        w = wake.WakeWord(lambda: None, verbose=False)
        w._load = lambda: (None, "", ["hey_jarvis_v0.1.onnx: ValueError: bad"])
        self.assertFalse(w.start())
        self.assertIn("bad", w.error)
        self.assertEqual(w.name, "")

    def test_start_loads_the_first_working_model(self):
        w = wake.WakeWord(lambda: None, verbose=False)
        w._load = lambda: (FakeModel(), "hey_jarvis_v0.1.onnx", [])
        self.assertTrue(w.start())
        self.assertEqual(w.name, "hey_jarvis_v0.1.onnx")
        self.assertEqual(w.error, "")


class Scoring(unittest.TestCase):
    def _started(self, score, threshold=0.5, fired=None):
        w = wake.WakeWord(lambda: (fired if fired is not None else []).append(1),
                          threshold, verbose=False)
        w._load = lambda: (FakeModel(score), "fake", [])
        self.assertTrue(w.start())
        w.feed(np.zeros(wake.CHUNK, dtype="float32"))
        time.sleep(0.4)
        return w

    def test_a_high_score_fires_and_a_low_one_does_not(self):
        fired = []
        w = self._started(0.9, 0.5, fired)
        self.assertEqual(fired, [1])
        self.assertEqual(w.hits, 1)
        self.assertGreaterEqual(w.score, 0.9)
        fired.clear()
        w2 = self._started(0.2, 0.5, fired)
        self.assertEqual(fired, [])
        self.assertEqual(w2.hits, 0)

    def test_a_bad_chunk_does_not_kill_the_thread(self):
        w = wake.WakeWord(lambda: None, verbose=False)
        w._load = lambda: (FakeModel(boom=True), "fake", [])
        self.assertTrue(w.start())
        w.feed(np.zeros(wake.CHUNK, dtype="float32"))
        time.sleep(0.3)
        w.feed(np.zeros(wake.CHUNK * 2, dtype="float32"))
        time.sleep(0.3)


class Defaults(unittest.TestCase):
    def test_threshold_is_openwakewords_usable_default(self):
        self.assertEqual(config.DEFAULTS["wake_word"]["threshold"], 0.5)


if __name__ == "__main__":
    unittest.main()
