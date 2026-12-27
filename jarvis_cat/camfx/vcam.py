"""The virtual camera: what Teams sees instead of your webcam.

UnityCapture is a DirectShow filter that maps a named shared block and republishes
it as a camera. The contract is a 32-byte header (width, height, stride, format,
timestamp, then reserved) followed by RGB pixels, guarded by a mutex, with the
Want and Sent events so frames are never torn.

Windows only. FakeSink has the same interface over a dict, so the renderer and the
tests run anywhere.
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

import numpy as np

NAME = "UnityCapture"
HEADER = 32
FORMAT_RGB24 = 0
PAGE_READWRITE = 0x04
FILE_MAP_ALL_ACCESS = 0xF001F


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
    """Sender for the installed filter."""

    name = "unitycapture"

    def __init__(self, width: int = 1280, height: int = 720, fps: int = 30, block: str = NAME):
        self.w, self.h, self.fps = width, height, fps
        self.block = block
        self.frames = 0
        self.last = None
        self.closed = False
        self.ok = False
        self.problem = ""
        self._k = ctypes.WinDLL("kernel32", use_last_error=True) if sys.platform == "win32" else None
        self._map = self._view = self._mutex = self._want = self._sent = None

    def open(self) -> bool:
        if self._k is None:
            self.problem = "not Windows"
            return False
        k = self._k
        try:
            size = HEADER + self.w * self.h * 3
            k.CreateFileMappingW.restype = wintypes.HANDLE
            self._map = k.CreateFileMappingW(wintypes.HANDLE(-1), None, PAGE_READWRITE, 0, size,
                                             str(self.block).encode("utf-16-le"))
            if not self._map:
                self.problem = f"CreateFileMapping failed ({ctypes.get_last_error()})"
                return False
            k.MapViewOfFile.restype = ctypes.c_void_p
            self._view = k.MapViewOfFile(self._map, FILE_MAP_ALL_ACCESS, 0, 0, size)
            if not self._view:
                self.problem = "MapViewOfFile failed"
                return False
            self._mutex = k.CreateMutexW(None, False, str(self.block + "_Mutex").encode("utf-16-le"))
            self._want = k.CreateEventW(None, False, False, str(self.block + "_Want").encode("utf-16-le"))
            self._sent = k.CreateEventW(None, False, False, str(self.block + "_Sent").encode("utf-16-le"))
            ctypes.memmove(self._view, (wintypes.DWORD * 5)(self.w, self.h, self.w * 3, FORMAT_RGB24, 0), 20)
            self.ok = True
            return True
        except Exception as exc:
            self.problem = str(exc)
            return False

    def send(self, rgb: np.ndarray) -> bool:
        if not self.ok or self.closed:
            return False
        k = self._k
        try:
            if self._mutex:
                k.WaitForSingleObject(self._mutex, 4)
            try:
                buf = np.ascontiguousarray(rgb, dtype=np.uint8).reshape(-1)
                ctypes.memmove(self._view + HEADER, buf.ctypes.data, buf.nbytes)
                ctypes.memmove(self._view + 16, np.uint32(int(time.monotonic() * 1000) & 0xFFFFFFFF).tobytes(), 4)
            finally:
                if self._mutex:
                    k.ReleaseMutex(self._mutex)
            if self._sent:
                k.SetEvent(self._sent)
            self.frames += 1
            self.last = rgb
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
            self._view = self._map = None


def make(width: int = 1280, height: int = 720, prefer_fake: bool = False):
    """The real sender on Windows, else the fake one."""
    if sys.platform == "win32" and not prefer_fake:
        return UnityCapture(width, height)
    return FakeSink(width, height)


class Receiver:
    """Read the block back out, the way a test or a second process would."""

    def __init__(self, width: int = 1280, height: int = 720, block: str = NAME):
        self.w, self.h, self.block = width, height, block
        self._k = ctypes.WinDLL("kernel32") if sys.platform == "win32" else None
        self._map = self._view = None

    def open(self) -> bool:
        if self._k is None:
            return False
        self._k.OpenFileMappingW.restype = wintypes.HANDLE
        self._map = self._k.OpenFileMappingW(FILE_MAP_ALL_ACCESS, False, str(self.block).encode("utf-16-le"))
        if not self._map:
            return False
        self._k.MapViewOfFile.restype = ctypes.c_void_p
        self._view = self._k.MapViewOfFile(self._map, FILE_MAP_ALL_ACCESS, 0, 0, HEADER + self.w * self.h * 3)
        return bool(self._view)

    def grab(self):
        if not self._view:
            return None
        raw = ctypes.string_at(self._view + HEADER, self.w * self.h * 3)
        return np.frombuffer(raw, np.uint8).reshape(self.h, self.w, 3)

    def close(self) -> None:
        if self._k and self._view:
            self._k.UnmapViewOfFile(self._view)
            self._k.CloseHandle(self._map)
            self._view = self._map = None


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
