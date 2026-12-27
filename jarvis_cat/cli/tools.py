"""The agent's hands in the shell: read, write, edit, list, glob, grep, run, git.

Every path is resolved against the folder the terminal was started in, and a
path that escapes it needs an explicit allow (the approver decides that).
"""

from __future__ import annotations

import fnmatch
import os
import subprocess
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next"}
MAX_READ = 120_000
MAX_OUT = 12_000
SHELL_TIMEOUT = 120

# name -> JSON schema for the model. Descriptions are short on purpose.
SCHEMA = [
    ("read_file", "Read a text file. Returns numbered lines.",
     {"path": "string", "start": "integer, optional first line", "end": "integer, optional last line"},
     ["path"]),
    ("write_file", "Create or replace a file with full content.",
     {"path": "string", "content": "string"}, ["path", "content"]),
    ("edit_file", "Replace an exact snippet in a file.",
     {"path": "string", "old": "string, exact text that must appear once", "new": "string",
      "replace_all": "boolean, optional"}, ["path", "old", "new"]),
    ("list_dir", "List a folder.", {"path": "string, optional"}, []),
    ("glob", "Find files by pattern, e.g. **/*.py.", {"pattern": "string"}, ["pattern"]),
    ("grep", "Search file contents with a regex.",
     {"pattern": "string", "path": "string, optional", "glob": "string, optional"}, ["pattern"]),
    ("run_shell", "Run a PowerShell command in the start folder.",
     {"command": "string", "timeout": "integer, optional seconds"}, ["command"]),
    ("git", "Git: status, diff, log, add, commit, push.",
     {"op": "string", "args": "string, optional", "message": "string, optional for commit"}, ["op"]),
    ("skydive", "Drive the screen when the job is in a GUI, not the shell.",
     {"goal": "string", "expect": "string, what the screen should look like after"}, ["goal"]),
    ("todo", "Replace the task's todo list.", {"items": "array of strings"}, ["items"]),
    ("exit_plan", "Leave plan mode and start doing the approved plan.", {}, []),
]
READ_ONLY = {"read_file", "list_dir", "glob", "grep", "todo", "exit_plan"}
GIT_SAFE = {"status", "diff", "log", "branch", "show"}


def specs() -> list[dict]:
    out = []
    for name, desc, props, required in SCHEMA:
        out.append({
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": {k: ({"type": "array", "items": {"type": "string"}}
                                   if v.startswith("array") else {"type": v.split(",")[0].strip()})
                               for k, v in props.items()},
                "required": required,
            },
        })
    return out


class Outside(RuntimeError):
    """A path that leaves the start folder."""


class Tools:
    def __init__(self, root: str) -> None:
        self.root = Path(root).resolve()
        self.outside_ok: set[str] = set()

    # --- paths ----------------------------------------------------------
    def resolve(self, raw: str) -> Path:
        path = Path(os.path.expandvars(os.path.expanduser(str(raw or "."))))
        path = path if path.is_absolute() else self.root / path
        path = path.resolve()
        if self.root not in path.parents and path != self.root and str(path) not in self.outside_ok:
            raise Outside(str(path))
        return path

    def allow_outside(self, raw: str) -> str:
        """Remember a path the user allowed, and hand back its full form."""
        path = Path(os.path.expandvars(os.path.expanduser(str(raw)))).resolve()
        self.outside_ok.add(str(path))
        return str(path)

    def rel(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def exists(self, raw: str) -> bool:
        try:
            return self.resolve(raw).exists()
        except Outside:
            return Path(raw).exists()

    # --- reading --------------------------------------------------------
    def read_file(self, path: str, start: int | None = None, end: int | None = None) -> str:
        target = self.resolve(path)
        if not target.is_file():
            return f"no such file: {path}"
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return f"could not read {path}: {exc}"
        if len(text) > MAX_READ:
            text = text[:MAX_READ] + f"\n... truncated ({len(text)} bytes)"
        lines = text.splitlines()
        lo = max((start or 1) - 1, 0)
        hi = min(end or len(lines), len(lines))
        width = len(str(hi))
        body = "\n".join(f"{i + 1:>{width}} {lines[i]}" for i in range(lo, hi))
        return body or "(empty file)"

    def list_dir(self, path: str = ".") -> str:
        target = self.resolve(path)
        if not target.is_dir():
            return f"no such folder: {path}"
        rows = []
        for entry in sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
            if entry.name in SKIP_DIRS:
                continue
            size = entry.stat().st_size if entry.is_file() else 0
            rows.append(f"{self.rel(entry)}{'/' if entry.is_dir() else ''}" + (f"  ({size} b)" if size else ""))
        return "\n".join(rows[:400]) or "(empty)"

    def glob(self, pattern: str) -> str:
        hits = []
        for path in self.root.rglob("*"):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if fnmatch.fnmatch(path.name, pattern) or fnmatch.fnmatch(self.rel(path), pattern):
                hits.append(self.rel(path))
        return "\n".join(sorted(hits)[:400]) or "(no matches)"

    def grep(self, pattern: str, path: str = ".", glob: str | None = None) -> str:
        import re
        try:
            rx = re.compile(pattern)
        except re.error as exc:
            return f"bad regex: {exc}"
        base = self.resolve(path)
        files = [base] if base.is_file() else [
            p for p in base.rglob("*")
            if p.is_file() and not any(part in SKIP_DIRS for part in p.parts)
            and (not glob or fnmatch.fnmatch(p.name, glob))
        ]
        hits, total = [], 0
        for item in sorted(files)[:2000]:
            try:
                for no, line in enumerate(item.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if rx.search(line):
                        hits.append(f"{self.rel(item)}:{no}: {line.strip()[:200]}")
                        total += 1
                        if total >= 300:
                            return "\n".join(hits) + "\n... more hits"
            except OSError:
                continue
        return "\n".join(hits) or "(no matches)"

    # --- writing --------------------------------------------------------
    def preview_write(self, path: str, content: str) -> tuple[Path, str, bool]:
        """(target, diff text, existed) without touching the disk."""
        from . import diff
        target = self.resolve(path)
        old = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
        existed = target.is_file()
        return target, diff.unified(old, content, self.rel(target)), existed

    def preview_edit(self, path: str, old: str, new: str, replace_all: bool = False) -> tuple[Path, str, str]:
        """(target, new full text, diff text). Raises ValueError when the match is not exact."""
        from . import diff
        target = self.resolve(path)
        if not target.is_file():
            raise ValueError(f"no such file: {path}")
        text = target.read_text(encoding="utf-8", errors="replace")
        if old not in text:
            raise ValueError("the old text does not appear in the file")
        if not replace_all and text.count(old) > 1:
            raise ValueError(f"the old text appears {text.count(old)} times; give more context or set replace_all")
        updated = text.replace(old, new) if replace_all else text.replace(old, new, 1)
        return target, updated, diff.unified(text, updated, self.rel(target))

    def commit_write(self, target: Path, content: str) -> str:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"wrote {self.rel(target)} ({len(content)} bytes)"

    # --- running --------------------------------------------------------
    def run_shell(self, command: str, timeout: int | None = None) -> str:
        limit = min(int(timeout or SHELL_TIMEOUT), 600)
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                cwd=str(self.root), capture_output=True, text=True, timeout=limit,
                errors="replace",
            )
        except subprocess.TimeoutExpired:
            return f"timed out after {limit}s"
        except OSError as exc:
            return f"could not start powershell: {exc}"
        body = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        body = body.strip() or "(no output)"
        if len(body) > MAX_OUT:
            body = body[:MAX_OUT] + f"\n... truncated ({len(body)} chars)"
        return f"[exit {proc.returncode}]\n{body}"

    def git(self, op: str, args: str = "", message: str = "") -> str:
        op = (op or "status").strip().lower()
        if op in GIT_SAFE:
            cmd = ["git", op] + (args.split() if args else [])
        elif op == "add":
            cmd = ["git", "add"] + (args.split() or ["-A"])
        elif op == "commit":
            cmd = ["git", "commit", "-m", message or args or "update"]
        elif op == "push":
            cmd = ["git", "push"] + (args.split() if args else [])
        else:
            return f"unknown git op: {op}"
        try:
            proc = subprocess.run(cmd, cwd=str(self.root), capture_output=True, text=True, timeout=180,
                                 errors="replace")
        except (subprocess.TimeoutExpired, OSError) as exc:
            return f"git failed: {exc}"
        body = ((proc.stdout or "") + (proc.stderr or "")).strip() or "(no output)"
        return f"[exit {proc.returncode}]\n" + body[:MAX_OUT]
