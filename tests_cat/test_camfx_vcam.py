"""The camera sender must speak UnityCapture's protocol (checked against a pretend kernel32)."""
import ctypes
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jarvis_cat.camfx import vcam  # noqa: E402


class Kernel:
    def __init__(self):
        self.watching = False
        self.buf = (ctypes.c_uint8 * 4096)()
        ctypes.c_uint32.from_buffer(self.buf).value = 4000
        self.signalled = []

    def OpenMutexA(self, a, i, name):
        return name if self.watching else None

    def CreateEventA(self, s, m, i, name):
        return name

    def OpenEventA(self, a, i, name):
        return name

    def OpenFileMappingA(self, a, i, name):
        return name

    def MapViewOfFile(self, *a):
        return ctypes.addressof(self.buf)

    def WaitForSingleObject(self, h, ms):
        return 0

    def SetEvent(self, h):
        self.signalled.append(h)

    def ReleaseMutex(self, h): pass
    def UnmapViewOfFile(self, v): pass
    def CloseHandle(self, h): pass


def test_waits_for_a_viewer_then_sends_rgba():
    k = Kernel()
    sink = vcam.UnityCapture(8, 4, kernel=k)
    frame = np.zeros((4, 8, 3), np.uint8)
    frame[0, 0] = (10, 20, 30)
    assert sink.open()
    assert not sink.send(frame)                 # Teams has not opened the camera
    k.watching = True
    assert sink.send(frame)
    head = np.frombuffer(k.buf, np.int32, 8)
    assert list(head[1:]) == [8, 4, 8, 0, 1, 1, 1000]
    assert list(np.frombuffer(k.buf, np.uint8, 4, vcam.HEADER + 3 * 8 * 4)) == [10, 20, 30, 255]
    assert k.signalled == [b"UnityCapture_Sent"]


def test_panel_gets_live_frames():
    from jarvis_cat.camfx.engine import Engine
    engine = Engine((64, 36), vcam.FakeSink(64, 36))
    seen = []
    engine.on_preview = seen.append
    engine.route = "live"
    engine.frame(np.zeros((36, 64, 3), np.uint8))
    assert len(seen) == 1 and engine.sink.frames == 1
