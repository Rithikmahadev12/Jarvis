"""Build dist/Jarvis/Jarvis.exe. Run on Windows from the repo root: python launcher/build.py"""

import ast
import os
from pathlib import Path

import PyInstaller.__main__
from openwakeword import utils

utils.download_models(["hey_jarvis_v0.1"])

# jarvis_cat is loaded from disk at run time, so PyInstaller has to be told what it imports.
needed = {"tkinter", "tkinter.simpledialog"}
for f in Path("jarvis_cat").glob("*.py"):
    for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            needed.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            needed.add(node.module)
needed -= {"__future__", "jarvis_cat"}

args = ["launcher/jarvis_launcher.py", "--name", "Jarvis", "--noconsole", "--noconfirm",
        "--exclude-module", "jarvis_cat",
        "--add-data", f"jarvis_cat{os.pathsep}seed/jarvis_cat",
        "--add-data", f"config.json{os.pathsep}seed",
        "--collect-all", "openwakeword", "--collect-all", "onnxruntime",
        "--collect-all", "sounddevice", "--collect-all", "soundfile"]
for name in sorted(needed):
    args += ["--hidden-import", name]
PyInstaller.__main__.run(args)
