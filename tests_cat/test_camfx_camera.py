"""A webcam that hands over black gets reopened, and video survives a finished effect."""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jarvis_cat.camfx import camera, session  # noqa: E402


class Cap:
    def isOpened(self): return True
    def release(self): pass
    def set(self, *a): pass


def test_black_frames_reopen_the_webcam_another_way():
    cam = camera.Camera(fps=5)
    cam._cv2 = SimpleNamespace(VideoCapture=lambda *a: Cap(), CAP_DSHOW=1, CAP_MSMF=2,
                               CAP_PROP_FRAME_WIDTH=3, CAP_PROP_FRAME_HEIGHT=4,
                               CAP_PROP_FPS=5, CAP_PROP_BUFFERSIZE=6)
    assert cam._open_mode(0)
    black, lit = np.zeros((32, 32, 3), np.uint8), np.full((32, 32, 3), 120, np.uint8)
    for _ in range(30):
        cam._watch(True, lit)
    assert cam.mode == 0
    for _ in range(10):
        cam._watch(True, black)
    assert cam.mode == 1


def test_video_keeps_flowing_after_an_effect_with_snaps_left():
    engine = SimpleNamespace(route="live", unload=lambda: setattr(engine, "route", "idle"))
    me = SimpleNamespace(engine=engine, budget=3, used=1, current=None, _set=lambda *a, **k: None)
    session.Session._finish_run(me)
    assert engine.route == "live"
