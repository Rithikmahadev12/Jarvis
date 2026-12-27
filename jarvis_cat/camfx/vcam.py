"""The virtual camera: what Teams sees instead of your webcam.

UnityCapture is a DirectShow filter that republishes a named shared block as a
camera. The block is a 32-byte header (max size, width, height, stride, format,
resize mode, mirror mode, timeout) followed by RGBA pixels, guarded by a mutex,
with Want and Sent events.

Windows only. FakeSink has the same interface over a dict, so the renderer and the
tests run anywhere.
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

import numpy as np

HEADER = 32
FORMAT_UINT8 = 0
RESIZE_LINEAR = 1
MIRROR_HORIZONTAL = 1          # our frames are selfie-mirrored; the call gets them unflipped
SYNCHRONIZE = 0x00100000
EVENT_MODIFY_STATE = 0x0002
FILE_MAP_WRITE = 0x0002


class FakeSink:
    """In-process stand-in: counts frames and keeps the last one."""

    name = "fake"

    def __init__(self, width: int = 1280, height: int = 720):
        self.w, self.h = width, height
        self.frames = 0
        self.last = None
        self.closed = False
        self.ok = True
        self.problem = ""

    def open(self) -> bool:
        return True

    def send(self, rgb: np.ndarray) -> bool:
        self.frames += 1
        self.last = rgb.copy()
        return True

    def close(self) -> None:
        self.closed = True


class UnityCapture:
    """Sender for the installed filter. Names and layout follow its Source/shared.inl.

    The camera app (Teams) creates most of the shared objects, so they only exist once
    it has opened the camera. send() keeps connecting until then.
    """

    name = "unitycapture"

    def __init__(self, width: int = 1280, height: int = 720, fps: int = 30, kernel=None):
        self.w, self.h, self.fps = width, height, fps
        self.frames = 0
        self.last = None
        self.closed = False
        self.ok = False
        self.problem = ""
        self._k = kernel or _kernel32()
        self._mutex = self._want = self._sent = self._map = self._view = None

    def open(self) -> bool:
        if self._k is None:
            self.problem = "not Windows"
            return False
        self.ok = True
        self._connect()                 # fine if nothing is watching yet
        return True

    def _connect(self) -> bool:
        if self._view:
            return True
        k = self._k
        # order matters: each side creates some objects and opens the other's
        self._mutex = self._mutex or k.OpenMutexA(SYNCHRONIZE, False, b"UnityCapture_Mutx")
        if not self._mutex:
            return False
        self._want = self._want or k.CreateEventA(None, False, False, b"UnityCapture_Want")
        self._sent = self._sent or k.OpenEventA(EVENT_MODIFY_STATE, False, b"UnityCapture_Sent")
        if not (self._want and self._sent):
            return False
        self._map = self._map or k.OpenFileMappingA(FILE_MAP_WRITE, False, b"UnityCapture_Data")
        if not self._map:
            return False
        self._view = k.MapViewOfFile(self._map, FILE_MAP_WRITE, 0, 0, 0)
        return bool(self._view)

    def send(self, rgb: np.ndarray) -> bool:
        if not self.ok or self.closed:
            return False
        k = self._k
        try:
            if not self._connect():
                self.problem = "no app has the camera open yet"
                return False
            h, w = rgb.shape[:2]
            rgba = np.full((h, w, 4), 255, np.uint8)
            rgba[..., :3] = rgb[::-1]          # DirectShow wants the bottom row first
            max_size = ctypes.c_uint32.from_address(self._view).value
            if rgba.nbytes > max_size:
                self.problem = "frame is too large for the camera filter"
                return False
            if k.WaitForSingleObject(self._mutex, 100) not in (0, 0x80):
                return False
            try:
                # width, height, stride (pixels), format, resize, mirror, timeout ms
                head = (ctypes.c_int32 * 7)(w, h, w, FORMAT_UINT8, RESIZE_LINEAR,
                                            MIRROR_HORIZONTAL, 1000)
                ctypes.memmove(self._view + 4, head, ctypes.sizeof(head))
                ctypes.memmove(self._view + HEADER, rgba.ctypes.data, rgba.nbytes)
            finally:
                k.ReleaseMutex(self._mutex)
            k.SetEvent(self._sent)
            self.frames += 1
            self.last = rgb
            self.problem = ""
            return True
        except Exception as exc:
            self.problem = str(exc)
            return False

    def close(self) -> None:
        self.closed = True
        if self._k is None:
            return
        try:
            if self._view:
                self._k.UnmapViewOfFile(self._view)
            for handle in (self._sent, self._want, self._mutex, self._map):
                if handle:
                    self._k.CloseHandle(handle)
        finally:
            self._mutex = self._want = self._sent = self._map = self._view = None


def _kernel32():
    if sys.platform != "win32":
        return None
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    H, D, B, S, P = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPCSTR, ctypes.c_void_p
    for name, res, args in (
            ("OpenMutexA", H, [D, B, S]), ("CreateEventA", H, [P, B, B, S]),
            ("OpenEventA", H, [D, B, S]), ("OpenFileMappingA", H, [D, B, S]),
            ("MapViewOfFile", P, [H, D, D, D, ctypes.c_size_t]), ("UnmapViewOfFile", B, [P]),
            ("WaitForSingleObject", D, [H, D]), ("ReleaseMutex", B, [H]),
            ("SetEvent", B, [H]), ("CloseHandle", B, [H])):
        fn = getattr(k, name)
        fn.restype, fn.argtypes = res, args
    return k


def make(width: int = 1280, height: int = 720, prefer_fake: bool = False):
    """The real sender on Windows, else the fake one."""
    if sys.platform == "win32" and not prefer_fake:
        return UnityCapture(width, height)
    return FakeSink(width, height)


# UnityCapture registers one CLSID per architecture: the 64-bit filter's first
# device is ...70010, the 32-bit one is ...70020 (Source/UnityCaptureFilter.cpp).
_DEVICE_CLSIDS = ("{5C2CD55C-92AD-4999-8666-912BD3E70010}", "{5C2CD55C-92AD-4999-8666-912BD3E70020}")


def installed() -> bool:
    """True when the UnityCapture filter is registered in the machine's CLSID table."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
    except Exception:
        return False
    for clsid in _DEVICE_CLSIDS:
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\InprocServer32"):
                return True
        except OSError:
            continue
    return False
