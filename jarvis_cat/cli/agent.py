"""The loop: think, call a tool, read what came back, carry on.

Rules it is held to (adapted from the Skydive planner prompt): look before you
edit, check the result of every step, wait for slow things instead of repeating
them, never say it is done before it has seen the end state, and clean up its
own mistakes.
"""

from __future__ import annotations

import threading
from pathlib import Path

from . import render, tools as tools_mod

MAX_ROUNDS = 60
HISTORY_KEEP = 30

SYSTEM = """You are Jarvis, working inside a PowerShell terminal in one Windows folder.

You do the work yourself with tools. You can read, search, write and edit files, run
PowerShell and use git. Only when a job genuinely lives on the screen and not in the shell
(a site in Chrome, signing in, clicking, seeing what a page really says) do you call
skydive; never use it for something a file read or a command already answers.

How to work:
- Look before you change anything: read the file or grep for the name first.
- One step at a time, and read the result before the next. A step that failed is not done.
- Edits match an exact snippet that appears once; include enough context to be unique.
- Slow things: wait and look again instead of starting the same thing twice.
- If you broke something, undo or fix it, then carry on.
- Never say a thing is finished until you have seen the result of it. Then summarise in a line.
- Be brief. No preamble, no restating the task, no offering to do what you could do now.
- Paths are relative to the folder you were started in. Say so before reaching outside it.
- Keep the todo list current while a task has more than two steps.
"""

PLAN_SYSTEM = """You are planning, not doing. Read and search as much as you need, then write the plan
as a short numbered list: what you will change, in which files, and how you will check it.
Call exit_plan when it is ready to show.
"""


def _result(ok: bool, body: str) -> str:
    return ("ok" if ok else "failed") + ":\n" + body


def _screenshots(root: Path, text: str) -> list[str]:
    """Image paths in a Skydive report that actually exist, newest-looking first."""
    here = Path(root)
    found: list[str] = []
    for word in text.replace("`", " ").split():
        token = word.strip(" \"'(),[]<>")
        if token.lower().rsplit(".", 1)[-1] not in ("png", "jpg", "jpeg", "webp"):
            continue
        path = Path(token)
        if not path.is_absolute():
            path = here / token
        if path.is_file() and str(path) not in found:
            found.append(str(path))
    return found[:3]


class Agent:
    """One task. Not reusable: build a new one per task."""

    def __init__(self, task: str, root: str, approver, model, session, hub=None) -> None:
        self.task = task
        self.tools = tools_mod.Tools(root)
        self.approver = approver
        self.model = model
        self.session = session
        self.hub = hub
        self.todos: list[str] = []
        self.stop = threading.Event()
        self._pending_error = ""
        self._outside_allowed = False

    # --- turning a call into an action ----------------------------------
    def _describe(self, name: str, args: dict) -> str:
        for key in ("path", "pattern", "command", "op", "goal"):
            if args.get(key):
                return str(args[key])[:120]
        return ""

    def _gate(self, name: str, args: dict) -> bool:
        """True when it may run. Shows a diff first for a write."""
        policy = self.approver.policy(name, args)
        if policy == "deny":
            render.out(render.dim(f"  plan mode: {name} held back"))
            return False
        preview = ""
        try:
            if name == "write_file":
                _t, preview, _e = self.tools.preview_write(args.get("path", ""), args.get("content", ""))
            elif name == "edit_file":
                _t, _u, preview = self.tools.preview_edit(
                    args.get("path", ""), args.get("old", ""), args.get("new", ""), bool(args.get("replace_all")))
        except ValueError as exc:
            render.out(render.red(f"  {exc}"))
            self._pending_error = str(exc)
            return False
        except tools_mod.Outside as exc:
            if not self.approver.ask(f"{name}: {exc}", "outside the start folder"):
                return False
            self._outside_allowed = True
            args["path"] = self.tools.allow_outside(str(exc).split(": ", 1)[-1])
            try:
                if name == "write_file":
                    _t, preview, _e = self.tools.preview_write(args["path"], args.get("content", ""))
                elif name == "edit_file":
                    _t, _u, preview = self.tools.preview_edit(
                        args["path"], args.get("old", ""), args.get("new", ""), bool(args.get("replace_all")))
            except (ValueError, tools_mod.Outside) as exc2:
                self._pending_error = str(exc2)
                return False
            policy = "auto"          # the outside allow covers this write
        if preview:
            render.diff_block(preview)
        if policy == "auto":
            return True
        question = self._describe(name, args) or name
        reason = "important" if self.approver.important(name, args) else "part of this task"
        return self.approver.ask(f"{name}: {question}", reason)

    def run_tool(self, name: str, args: dict) -> str:
        """Execute one call. Returns the text handed back to the model."""
        self._pending_error = ""
        if name == "todo":
            self.todos = [str(i) for i in (args.get("items") or [])][:20]
            self._print_todos()
            return _result(True, "\n".join(self.todos))
        if name == "exit_plan":
            self.approver.approve_plan()
            return _result(True, "plan mode off")
        if name == "skydive":
            return self._skydive(str(args.get("goal") or ""), str(args.get("expect") or ""))
        if not self._gate(name, args):
            if self._pending_error:
                return _result(False, self._pending_error)
            return _result(False, "the user said no (or plan mode held it back)")
        try:
            if name == "read_file":
                out = self.tools.read_file(args["path"], args.get("start"), args.get("end"))
            elif name == "write_file":
                target, _d, _e = self.tools.preview_write(args["path"], args.get("content", ""))
                out = self.tools.commit_write(target, args.get("content", ""))
            elif name == "edit_file":
                target, updated, _d = self.tools.preview_edit(
                    args["path"], args.get("old", ""), args.get("new", ""), bool(args.get("replace_all")))
                out = self.tools.commit_write(target, updated)
            elif name == "list_dir":
                out = self.tools.list_dir(args.get("path") or ".")
            elif name == "glob":
                out = self.tools.glob(args.get("pattern", "*"))
            elif name == "grep":
                out = self.tools.grep(args.get("pattern", ""), args.get("path") or ".", args.get("glob"))
            elif name == "run_shell":
                out = self.tools.run_shell(args.get("command", ""), args.get("timeout"))
            elif name == "git":
                out = self.tools.git(str(args.get("op") or "status"), str(args.get("args") or ""),
                                     str(args.get("message") or ""))
            else:
                return _result(False, f"unknown tool {name}")
        except (KeyError, OSError, ValueError, tools_mod.Outside) as exc:
            return _result(False, f"{type(exc).__name__}: {exc}")
        if out:
            render.out(render.dim("  " + out.splitlines()[0][:160]))
        return _result(True, out)

    def _skydive(self, goal: str, expect: str) -> str:
        if self.hub is None or not self.hub.usable:
            return _result(False, "the Jarvis app is not running (start it), so Skydive cannot drive the screen")
        if not self.approver.ask(f"use the screen: {goal}", "Skydive will click and type on this PC"):
            return _result(False, "the user said no")
        render.step("skydive", goal)
        lines: list[str] = []

        def on_line(text: str) -> None:
            if text:
                lines.append(text)
                render.out("    " + text)

        summary = self.hub.skydive(goal, expect, on_line)
        render.out(render.dim("  " + (summary or "done")[:300].replace("\n", " ")))
        tail = ("\nsteps:\n" + "\n".join(lines[-12:])) if lines else ""
        body = (summary or "done") + tail
        shots = _screenshots(self.tools.root, body)
        if shots:
            seen = self.model.describe(shots)
            body += "\n\nscreen: " + (seen or "(no vision model, paths above)")
        return _result(True, body)

    def _print_todos(self) -> None:
        for i, item in enumerate(self.todos, 1):
            render.out(render.dim(f"  {i}. {item}"))

    # --- the loop -------------------------------------------------------
    def messages(self, history: list[dict]) -> list[dict]:
        system = SYSTEM + ("\n\n" + PLAN_SYSTEM if getattr(self.approver, "planning", False) else "")
        if self.todos:
            system += "\n\nTodo:\n" + "\n".join(f"- {t}" for t in self.todos)
        return [{"role": "system", "content": system}] + list(history[-HISTORY_KEEP:])

    def step(self, history: list[dict]) -> tuple[str, list[dict], str]:
        """One model turn: (text, tool calls, error)."""
        text, calls, error = self.model.ask(self.messages(history), tools_mod.specs())
        if text:
            render.out(text)
        return text, calls, error


def compact_note(history: list[dict]) -> str:
    """A crude squeeze: what was asked, which files were touched."""
    files: list[str] = []
    for msg in history:
        for word in (msg.get("content") or "").split():
            name = word.strip("`'\"(),")
            if "." in name and "/" not in name and len(name) < 60 and not name.startswith("http"):
                if name not in files:
                    files.append(name)
    head = next((m.get("content") for m in history if m.get("role") == "user"), "")
    return ("Earlier in this session: " + (head or "(no prompt kept)")[:400]
            + (("\nFiles seen: " + ", ".join(files[:20])) if files else ""))
