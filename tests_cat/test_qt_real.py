"""The teach screen and the Senses hub need real Qt, which the controller tests stub out. Run them in a child process."""
import os
import subprocess
import sys
import threading

import pytest

pytest.importorskip("cv2")
HERE = os.path.dirname(os.path.abspath(__file__))


def _disarm_failsafe_timers():
    """Controller.shutdown() arms an 8 second os._exit(0) failsafe so the terminal never hangs. Earlier controller
    tests call shutdown, so a slow test after them would end the whole pytest run with exit 0 and no summary."""
    for t in threading.enumerate():
        if isinstance(t, threading.Timer):
            t.cancel()


def test_picker_and_senses_against_real_qt():
    _disarm_failsafe_timers()
    probe = subprocess.run([sys.executable, "-c", "import PySide6.QtTest"], capture_output=True)
    if probe.returncode != 0:
        pytest.skip("real PySide6 not installed")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    r = subprocess.run([sys.executable, os.path.join(HERE, "qt_real_checks.py")], capture_output=True, text=True,
                       timeout=120, env=env)
    assert r.returncode == 0 and "QT REAL CHECKS OK" in r.stdout, r.stdout + r.stderr
