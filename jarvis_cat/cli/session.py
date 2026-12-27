"""Transcripts on disk, so a long job can be picked up again."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

MAX_PROMPT = 60_000


def folder() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    path = root / "JarvisApp" / "cli-sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid():x}"


class Session:
    """Append-only jsonl: the prompts, the tool calls, the diffs and the answers."""

    def __init__(self, ident: str | None = None, cwd: str = "") -> None:
        self.id = ident or new_id()
        self.cwd = cwd or os.getcwd()
        self.path = folder() / f"{self.id}.jsonl"
        if ident:
            self._trim_since_resume()
        else:
            self.write({"kind": "start", "cwd": self.cwd, "at": time.time()})

    # --- writing ---------------------------------------------------------
    def write(self, record: dict) -> None:
        record.setdefault("at", time.time())
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def turn(self, role: str, text: str) -> None:
        self.write({"kind": "msg", "role": role, "text": (text or "")[:MAX_PROMPT]})

    def tool(self, name: str, args: dict, result: str) -> None:
        self.write({"kind": "tool", "name": name, "args": args, "result": (result or "")[:MAX_PROMPT]})

    def answer(self, prompt_id: str, ok: bool) -> None:
        self.write({"kind": "answer", "id": prompt_id, "ok": bool(ok)})

    # --- reading --------------------------------------------------------
    def records(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def history(self, limit: int = 40) -> list[dict]:
        """The turns to replay, already shaped as chat messages."""
        out: list[dict] = []
        for rec in self.records():
            if rec.get("kind") == "msg":
                out.append({"role": rec.get("role") or "user", "content": rec.get("text") or ""})
            elif rec.get("kind") == "tool":
                out.append({"role": "tool", "name": rec.get("name") or "", "content": rec.get("result") or ""})
        keep = out[-limit:]
        while keep and keep[0].get("role") == "tool":
            keep.pop(0)
        return keep

    def _trim_since_resume(self) -> None:
        self.write({"kind": "resume", "at": time.time()})


def resolve(ident: str) -> Session | None:
    """Open a transcript by id or by its prefix; the newest match wins."""
    found = sorted(folder().glob(f"{ident}*.jsonl"))
    if not found:
        return None
    path = found[-1]
    sess = Session(path.stem)
    start = next((r for r in sess.records() if r.get("kind") == "start"), {})
    sess.cwd = start.get("cwd") or os.getcwd()
    return sess


def latest() -> Session | None:
    found = sorted(folder().glob("*.jsonl"))
    return resolve(found[-1].stem) if found else None
