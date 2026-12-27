"""Virtual camera out. Clean pass-through until something is armed, so Teams sits on it.

No OBS. The backend is UnityCapture (a directshow filter, one DLL, registered once by
install-camfx.ps1), with the OBS driver used only when the machine already has it.
While no rule is armed the frames are pushed untouched, so the call looks exactly like
a normal webcam; a snap overlays the effect on the frames being written and the next
frame after the window is clean again.
"""

from __future__ import annotations

from typing import Optional

# UnityCapture first: it ships its own filter, so nothing else has to be installed.
BACKENDS = ("unitycapture", "obs", "v4l2loopback")
DEVICE_HINT = "Unity Video Capture"


def probe() -> tuple:
    """Is there a usable virtual camera backend? Never raises."""
    try:
        import pyvirtualcam
    except Exception:
        return False, "pyvirtualcam is not installed"
    last = "none tried"
    for backend in BACKENDS:
        try:
            with pyvirtualcam.Camera(width=64, height=64, fps=30, backend=backend,
                                     fmt=pyvirtualcam.PixelFormat.BGR) as cam:
                return True, f"virtual camera ready ({getattr(cam, 'device', backend)})"
        except Exception as exc:
            last = f"{backend}: {type(exc).__name__}"
    return False, f"no virtual camera backend ({last})"


def driver_hint() -> str:
    """One line the installer and the error path both use."""
    return (f"the virtual camera filter is not registered - run install-camfx.ps1 once "
            f"(it registers '{DEVICE_HINT}'), then pick '{DEVICE_HINT}' in Teams")


class VirtualCam:
    """Thin wrapper: open once, send frames, close on stop. Never raises at the caller."""

    def __init__(self, width: int = 1280, height: int = 720, fps: int = 30,
                 backend: Optional[str] = None) -> None:
        self.width, self.height, self.fps = width, height, fps
        self.backend = backend
        self._cam = None
        self.dropped = 0

    def open(self) -> tuple:
        try:
            import pyvirtualcam
        except Exception:
            return False, "pyvirtualcam is not installed"
        for backend in ([self.backend] if self.backend else list(BACKENDS)):
            try:
                self._cam = pyvirtualcam.Camera(width=self.width, height=self.height, fps=self.fps,
                                                backend=backend, fmt=pyvirtualcam.PixelFormat.BGR)
                self.backend = backend
                return True, f"publishing as {self._cam.device}"
            except Exception:
                self._cam = None
        return False, driver_hint()

    @property
    def live(self) -> bool:
        return self._cam is not None

    def send(self, frame) -> bool:
        if self._cam is None:
            return False
        try:
            self._cam.send(frame)
            self._cam.sleep_until_next_frame()
            return True
        except Exception:
            self.dropped += 1
            return False

    def close(self) -> None:
        if self._cam is not None:
            try:
                self._cam.close()
            finally:
                self._cam = None


class FakeCam:
    """Stand-in for the tests and for a machine with no driver: counts frames."""

    live = True

    def __init__(self) -> None:
        self.sent = 0

    def send(self, frame) -> bool:
        self.sent += 1
        return True

    def close(self) -> None:
        return None
