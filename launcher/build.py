"""Build dist/Jarvis/Jarvis.exe. Run on Windows from the repo root: python launcher/build.py"""

import ast
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import PyInstaller.__main__
from openwakeword import utils

utils.download_models(["hey_jarvis_v0.1"])


def env_value(name: str) -> str:
    """Name from the environment, then from the repo-root .env, else "". Only the address is baked, never keys.

    The environment wins so a CI runner can bake the address without a .env file, which is
    gitignored and therefore never present on one.
    """
    from_env = os.environ.get(name, "").strip()
    if from_env:
        return from_env
    try:
        text = Path(".env").read_text(encoding="utf-8-sig")
    except OSError:
        return ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        if key == name:
            return value.strip().strip("\"'")
    return ""


def is_module(name: str) -> bool:
    """True when name is itself a module, as ImageStat is in "from PIL import ImageStat"."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):     # the parent is not a package, or is not installed
        return False


# jarvis_cat is loaded from disk at run time, so PyInstaller has to be told what it imports.
needed = {"tkinter", "tkinter.simpledialog"}
for f in Path("jarvis_cat").rglob("*.py"):
    for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            needed.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            needed.add(node.module)
            needed.update(n for n in (f"{node.module}.{a.name}" for a in node.names) if is_module(n))
needed = {n for n in needed if n.split(".")[0] not in ("__future__", "jarvis_cat", "freefall")}

args = ["launcher/jarvis_launcher.py", "--name", "Jarvis", "--noconsole", "--noconfirm",
        "--exclude-module", "jarvis_cat",
        "--add-data", f"jarvis_cat{os.pathsep}seed/jarvis_cat",
        "--add-data", f"config.json{os.pathsep}seed",
        "--add-data", f"effects{os.pathsep}seed/effects",
        "--collect-all", "openwakeword", "--collect-all", "onnxruntime",
        "--collect-all", "sounddevice", "--collect-all", "soundfile", "--collect-all", "certifi"]

# The address is baked in so the exe arrives knowing its server and asks nothing on first run.
url = env_value("JARVIS_URL")
if url:
    baked = Path(tempfile.mkdtemp()) / "launcher.json"
    baked.write_text(json.dumps({"server_url": url}, indent=2), encoding="utf-8")
    args += ["--add-data", f"{baked}{os.pathsep}seed/launcher.json"]
    print(f"baking JARVIS_URL into the seed: {url}")
else:
    print("no JARVIS_URL in the environment or .env: the exe will ask for the address on first run")
    print("a CI build needs the repo variable vars.JARVIS_URL set, or it ships an exe that asks")

# The template ships; the real .env does not, so a rebuild never overwrites local keys.
if Path(".env.example").exists():
    args += ["--add-data", f".env.example{os.pathsep}seed/.env.example"]

# The wake model has to be inside the exe. openwakeword's download writes into its
# own package folder, and --collect-all is not guaranteed to ship it — with no
# model file the packaged build reported 'wake: off' and "hey jarvis" did nothing.
try:
    import openwakeword as _ow
    _models = Path(_ow.__file__).resolve().parent / "resources" / "models"
    if _models.exists():
        args += ["--add-data", f"{_models}{os.pathsep}openwakeword/resources/models"]
        print(f"bundling the wake models from {_models}")
    else:
        print("no openwakeword models folder: the exe will ship with no wake word")
except Exception as exc:
    print(f"openwakeword models not bundled: {exc}")

# The notch is OpenPixel's island. Its source is vendored, so publish the exe from it
# and carry the output as openpixel/: without that the packaged app has no island and
# falls back to the Tk one. A failed publish is loud but not fatal, by design.
openpixel_out = Path("openpixel-out")
if Path("third_party/openpixel/OpenPixel.csproj").exists() and not os.environ.get("JARVIS_NO_OPENPIXEL"):
    print("building OpenPixel for the notch")
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                           "-File", "tools/openpixel/build.ps1", "-OutputDir", str(openpixel_out)],
                          cwd=str(Path.cwd()))
    if done.returncode != 0:
        print(f"OpenPixel build failed (exit {done.returncode}): the exe will ship with the Tk island only")
if Path("third_party/openpixel/OpenPixel.csproj").exists():
    args += ["--add-data", f"third_party/openpixel{os.pathsep}third_party/openpixel"]
if (openpixel_out / "JarvisPixel.exe").exists():
    args += ["--add-data", f"{openpixel_out}{os.pathsep}openpixel"]
    print(f"bundling the island from {openpixel_out}")
else:
    print("no JarvisPixel.exe: the exe will ship with the Tk island only")

# surface.py pulls Pillow in inside its functions, so the sweep above never sees it.
# Without these the packed exe has no renderer and every shape falls back to a polygon.
needed.update({"PIL", "PIL.Image", "PIL.ImageDraw", "PIL.ImageTk", "PIL.ImageChops"})

for name in sorted(needed):
    args += ["--hidden-import", name]
PyInstaller.__main__.run(args)
