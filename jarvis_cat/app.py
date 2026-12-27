"""Controller and command line entry point for jarvis-cat."""

from __future__ import annotations

import argparse
import os
import signal
import sys
from typing import Optional

from . import __version__, config
from .clap import run_mic_test

def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(prog="jarvis-cat", description="Clap twice. The Jarvis cat shows up.")
    ap.add_argument("--now", action="store_true", help="show the cat immediately instead of waiting for claps")
    ap.add_argument("--no-mic", action="store_true", help="skip the microphone (use with --now)")
    ap.add_argument("--no-server", action="store_true", help="do not start the Jarvis server myself")
    ap.add_argument("--no-bridge", action="store_true", help="do not open the terminal agent door")
    ap.add_argument("--url", help="Jarvis server URL, default http://localhost:3000")
    ap.add_argument("--sensitivity", type=float, help="clap sensitivity, 1.0 default, higher is easier")
    ap.add_argument("--mic-device", help="sounddevice index or name")
    ap.add_argument("--test-mic", action="store_true", help="show a live mic meter to tune claps, then exit")
    ap.add_argument("--test-wake", action="store_true", help="print the \"hey jarvis\" score to tune it, then exit")
    ap.add_argument("--notch-child", action="store_true", help="run only the notch island (internal)")
    ap.add_argument("--version", action="version", version=f"jarvis-cat {__version__}")
    args = ap.parse_args(argv)

    if args.notch_child:
        from . import notch
        notch.main()
        return 0

    cfg = config.load()
    if args.url:
        cfg["server_url"] = args.url.rstrip("/")
    if args.no_server:
        cfg["spawn_server"] = False
    if args.no_bridge:
        cfg["bridge"] = False
    if args.sensitivity:
        cfg["claps"]["sensitivity"] = args.sensitivity
    if args.mic_device is not None:
        cfg["mic_device"] = int(args.mic_device) if args.mic_device.isdigit() else args.mic_device

    if args.test_mic:
        run_mic_test(cfg["claps"]["sensitivity"], cfg["mic_device"])
        return 0

    if args.test_wake:
        from .wake import run_wake_test
        wcfg = cfg.get("wake_word") or {}
        return run_wake_test(float(wcfg.get("threshold", 0.5)), cfg.get("mic_device"))

    if sys.platform.startswith("linux") and os.environ.get("XDG_SESSION_TYPE") == "wayland":
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")   # Wayland will not let a window place itself

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from .controller import Controller

    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Jarvis Cat")
    ctrl = Controller(app, cfg)

    signal.signal(signal.SIGINT, lambda *_: ctrl.shutdown())
    signal.signal(signal.SIGTERM, lambda *_: ctrl.shutdown())
    keepalive = QTimer()
    keepalive.timeout.connect(lambda: None)        # lets Python see Ctrl+C while Qt runs
    keepalive.start(250)

    ctrl.start(show_now=args.now, use_mic=not args.no_mic)
    from .tray import make_tray
    tray = make_tray(app, ctrl)   # noqa: F841  (must stay alive)
    code = app.exec()
    ctrl.server.shutdown()
    return code
