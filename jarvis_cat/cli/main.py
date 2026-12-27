"""jarvis — the terminal agent. Type a task and it works in this folder.

  jarvis                     open the prompt in this folder
  jarvis "find the bug"      run one task and print it
  jarvis -p --plan "..."     plan first, read-only until you approve
"""

from __future__ import annotations

import argparse
import os
import sys

from . import agent as agent_mod, approve, model as model_mod, render, session as session_mod
from .. import bridge as bridge_mod

BANNER = "jarvis · terminal agent · {cwd}"
HELP = """/plan  read-only until the plan is approved    /yolo  only important asks
/allow /deny  answer an open prompt               /stop  stop this task
/clear  forget the turns                          /compact  squeeze the history
/resume <id>  pick a session up                   /model <name>  switch model
/exit  leave (or ctrl+c twice)"""


class Console:
    def __init__(self, args) -> None:
        self.args = args
        self.plan_mode = bool(args.plan)
        self.yolo = bool(args.yolo)
        self.model = model_mod.Model(args.model)
        self.hub = bridge_mod.BridgeClient()
        self.current: agent_mod.Agent | None = None
        self.approver: approve.Approver | None = None
        self.session = session_mod.Session(None, os.getcwd())
        self.interrupts = 0
        self.leaving = False
        self.warned = False

    # --- one task -------------------------------------------------------
    def task(self, text: str) -> int:
        if not text.strip():
            return 0
        why = self.model.available()
        if why:
            render.out(render.red(why))
            return 2
        if not self.hub.usable and not self.warned:
            self.warned = True
            render.out(render.yellow("  jarvis is not running: the notch and whatsapp get no prompts, skydive cannot start"))
            render.out(render.yellow("  start jarvis from the tray, then run the task again"))
        cls = approve.Plan if self.plan_mode else approve.Approver
        self.approver = cls(text, render, self.hub if self.hub.usable else None, self.yolo)
        self.current = agent_mod.Agent(text, os.getcwd(), self.approver, self.model, self.session, self.hub)
        if self.plan_mode:
            render.out(render.blue("plan mode: reading only"))
        self.session.turn("user", text)
        history = self.session.history(60)[-30:]
        code = 0
        for _round in range(agent_mod.MAX_ROUNDS):
            if self.current is None or self.current.stop.is_set():
                render.out(render.yellow("  stopped"))
                code = 130
                break
            text_out, calls, error = self.current.step(history)
            if error and not calls:
                render.out(render.red("  " + error))
                code = 1
                break
            if text_out:
                history.append({"role": "assistant", "content": text_out})
                self.session.turn("assistant", text_out)
            if not calls:
                break
            for call in calls:
                result = self.current.run_tool(call["name"], call.get("args") or {})
                self.session.tool(call["name"], call.get("args") or {}, result)
                history.append({"role": "tool", "name": call["name"], "content": result})
        self.current, self.approver = None, None
        return code

    # --- the prompt -----------------------------------------------------
    def repl(self) -> int:
        render.out(render.bold(BANNER.format(cwd=os.getcwd())))
        render.out(render.dim("type a task · /help for commands"))
        while True:
            try:
                line = input(render.blue("jarvis> ")).strip()
            except (KeyboardInterrupt, EOFError) as exc:
                render.out("")
                if isinstance(exc, KeyboardInterrupt) and self.current is not None:
                    self.interrupts += 1
                    self.hub.stop()
                    if self.approver:
                        self.approver.interrupt()
                    self.current.stop.set()
                    self.current = None
                    continue
                render.out(render.dim("bye"))
                return 0
            if not line:
                continue
            if self.command(line):
                if self.leaving:
                    render.out(render.dim("bye"))
                    return 0
                continue
            self.task(line)

    def command(self, line: str) -> bool:
        word, _sp, rest = line.partition(" ")
        word = word.lower()
        if word in ("/exit", "/quit"):
            self.leaving = True
            return True
        if word == "/help":
            render.out(HELP)
        elif word == "/plan":
            self.plan_mode = True
            render.out(render.dim("plan mode on for the next task"))
        elif word == "/yolo":
            self.yolo = True
            render.out(render.dim("only important steps will ask now"))
        elif word == "/allow":
            render.out(render.dim("allowed" if self._answer(True) else "nothing is waiting"))
        elif word == "/deny":
            render.out(render.dim("denied" if self._answer(False) else "nothing is waiting"))
        elif word == "/stop":
            self.hub.stop()
            if self.current is not None:
                self.current.stop.set()
            if self.approver:
                self.approver.interrupt()
            render.out(render.dim("stop sent"))
        elif word == "/clear":
            self.session = session_mod.Session(None, os.getcwd())
            render.out(render.dim("history cleared"))
        elif word == "/compact":
            self.session.turn("user", agent_mod.compact_note(self.session.history(200)))
            render.out(render.dim("squeezed"))
        elif word == "/resume":
            found = session_mod.resolve(rest.strip()) if rest.strip() else session_mod.latest()
            if not found:
                render.out(render.red("no such session"))
            else:
                self.session = found
                render.out(render.dim(f"resumed {found.id} ({len(found.history())} turns)"))
        elif word == "/model":
            self.model = model_mod.Model(rest.strip())
            render.out(render.dim("model: " + (rest.strip() or "auto")))
        else:
            return False
        return True

    def _answer(self, ok: bool) -> bool:
        return bool(self.approver and self.approver.answer_here(ok))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="jarvis", description="Jarvis in this folder, like a terminal agent.")
    ap.add_argument("task", nargs="*", help="what to do; empty opens the prompt")
    ap.add_argument("-p", "--print", action="store_true", help="run one task and exit")
    ap.add_argument("--plan", action="store_true", help="read-only until the plan is approved")
    ap.add_argument("--yolo", action="store_true", help="only important steps ask")
    ap.add_argument("--resume", help="continue a session by id")
    ap.add_argument("--model", help="gemini:<model> or nvidia:<model>")
    args = ap.parse_args(argv)

    found = None
    if args.resume:
        found = session_mod.resolve(args.resume)
        if found and os.path.isdir(found.cwd):
            os.chdir(found.cwd)
    console = Console(args)
    if found:
        console.session = found
        render.out(render.dim(f"resumed {found.id}"))
    task = " ".join(args.task).strip()
    if task:
        return console.task(task)
    if args.print:
        return console.task(sys.stdin.readline().strip())
    return console.repl()


if __name__ == "__main__":
    raise SystemExit(main())
