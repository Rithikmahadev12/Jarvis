"""Easy requests done directly, with no screenshots and no model: open an app or site, run hello world.

`plan(text)` returns a job or None. A job returns the sentence to say, or None when it could not do
it, so the caller hands the request to Skydive instead. Only a whole sentence matches: anything with
extra steps is left to Skydive rather than half done.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from . import actions

_VSCODE = r"(?:vs\s*code|v\.?\s?s\.?\s?code|visual studio code)"
_HELLO = re.compile(
    rf"^(?:(?:open|launch|start)\s+(?:up\s+)?{_VSCODE}\s*(?:,\s*)?(?:and then|and|then)\s+)?"
    r"(?:(?:run|make|write|create)\s+(?:(?:a|the)\s+)?(?:python\s+)?(?:code\s+(?:to\s+|that\s+)?"
    r"(?:(?:make|makes)\s+(?:it\s+)?)?(?:say\s+|says\s+|print\s+|prints\s+)?)?)"
    rf"hello[\s,]*world(?:\s+(?:program|script|code))?(?:\s+in\s+(?:python|{_VSCODE}))*$", re.I)
_OPEN = re.compile(r"^(?:open|launch|start)\s+(?:up\s+)?(?:the\s+|my\s+)?(?P<name>[\w .+&'-]{2,40}?)"
                   r"(?:\s+(?:app|application|program))?$", re.I)
_MORE = re.compile(r"\b(?:and|then|in|on|with|new|file|tab|window|it|this|that|folder)\b", re.I)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _clean(text: str) -> str:
    text = actions._LEAD.sub("", (text or "").strip())
    return re.sub(r"[\s.!?]+$", "", re.sub(r"\s+please$", "", text.rstrip(" .!?"), flags=re.I))


def _norm(name: str) -> str:
    name = re.sub(r"[^a-z0-9]", "", name.lower())
    return "visualstudiocode" if name in ("vscode", "code") else name


def plan(text: str) -> Optional[Callable[[], Optional[str]]]:
    said = _clean(text)
    if _HELLO.match(said):
        return hello_world
    act = actions.parse_action(said)
    if act and act.kind in ("site", "youtube"):
        return lambda: _done(actions.run(act))
    opened = _OPEN.match(said)
    if opened and not _MORE.search(opened["name"]):
        return lambda: open_app(opened["name"].lower(), act)
    return None


def _done(result) -> Optional[str]:
    ok, message = result
    return message if ok else None


def find_vscode() -> Optional[str]:
    for root, rest in (("LOCALAPPDATA", r"Programs\Microsoft VS Code\Code.exe"),
                       ("ProgramFiles", r"Microsoft VS Code\Code.exe")):
        path = Path(os.environ.get(root, "")) / rest
        if os.environ.get(root) and path.is_file():
            return str(path)
    return shutil.which("code")


def works(python: str) -> bool:
    """The Microsoft Store placeholder is on PATH too, so only a Python that really runs counts."""
    try:
        return subprocess.run([python, "-c", "print(1)"], capture_output=True, text=True, timeout=15,
                              creationflags=_NO_WINDOW).stdout.strip() == "1"
    except (OSError, subprocess.SubprocessError):
        return False


def find_python() -> Optional[str]:
    found = [shutil.which(name) for name in ("py", "python", "python3")]
    local = os.environ.get("LOCALAPPDATA")            # installed, but not on the PATH Jarvis started with
    if local:
        for pattern in ("Programs/Python/Python*/python.exe", "Python/pythoncore-*/python.exe",
                        "Microsoft/WindowsApps/py.exe"):
            found += [str(p) for p in sorted(Path(local).glob(pattern), reverse=True)]
    return next((p for p in found if p and works(p)), None)


def start_apps() -> list[dict]:
    """Everything in the Start menu, Store apps included."""
    if sys.platform != "win32":
        return []
    out = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
                         capture_output=True, text=True, timeout=15, creationflags=_NO_WINDOW).stdout
    found = json.loads(out or "[]")
    return found if isinstance(found, list) else [found]


def open_app(name: str, act=None, apps: Callable[[], list] = start_apps) -> Optional[str]:
    try:
        if _norm(name) == "visualstudiocode" and (code := find_vscode()):
            subprocess.Popen([code], creationflags=_NO_WINDOW)
            return "Opening VS Code."
        if act and act.kind == "app" and name in actions._apps():
            ok, message = actions.run(act)
            if ok:
                return message
        listed = apps()
        wanted = _norm(name)
        hits = [a for a in listed if _norm(a["Name"]) == wanted]
        if not hits and len(wanted) >= 4:
            hits = [a for a in listed if _norm(a["Name"]).startswith(wanted)]
        if len(hits) != 1:                            # none, or a guess between several
            return None
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + hits[0]["AppID"]])
        return f"Opening {hits[0]['Name']}."
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"  quick   : could not open {name}: {type(exc).__name__}: {exc}")
        return None


def hello_world(folder: Optional[Path] = None) -> str:
    folder = folder or Path.home() / "JarvisScripts"
    python = find_python()
    # no Python: PowerShell is already on every Windows PC, so say hello with that instead
    shell = None if python else (shutil.which("powershell") or shutil.which("pwsh"))
    suffix, code_text = (".ps1", "Write-Output 'hello world'\n") if shell else (".py", 'print("hello world")\n')
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path, n = folder / f"hello{suffix}", 1
        while path.exists() and path.read_text(errors="replace") != code_text:     # never overwrite yours
            n += 1
            path = folder / f"hello_{n}{suffix}"
        path.write_text(code_text)
        editor = find_vscode()
        if editor:
            subprocess.Popen([editor, str(path)], creationflags=_NO_WINDOW)
        where = f"{path.name} is in {folder}" + (" and open in VS Code" if editor else ". I couldn't find VS Code")
        if not (python or shell):
            return f"{where}. I found nothing on this PC to run it with."
        # the line itself is passed to PowerShell, so its script policy doesn't get in the way
        command = [python, str(path)] if python else [shell, "-NoProfile", "-Command", code_text.strip()]
        ran = subprocess.run(command, capture_output=True, text=True, timeout=30, creationflags=_NO_WINDOW)
        if ran.returncode or ran.stdout.strip() != "hello world":
            why = (ran.stderr.strip().splitlines() or [f"exit code {ran.returncode}"])[0]
            return f"{where}, but running it failed: {why}"
        if sys.platform == "win32":                  # a window that stays up, so you can see it
            window = ["cmd", "/k", *command] if python else [shell, "-NoExit", *command[1:]]
            subprocess.Popen(window, creationflags=subprocess.CREATE_NEW_CONSOLE)
        how = "" if python else " with PowerShell, since Python isn't installed"
        return f"Done. It printed hello world{how}. {where}."
    except (OSError, subprocess.SubprocessError) as exc:
        return f"I couldn't finish hello world: {type(exc).__name__}: {exc}"
