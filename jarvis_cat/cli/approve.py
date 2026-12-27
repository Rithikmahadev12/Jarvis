"""What the agent may do on its own, and the one prompt that asks the user.

Reads never ask. One allow covers the task's routine steps (writes, edits, shell, git).
Sending, deleting, paying, force-pushing, closing things and anything outside the start
folder always ask, even after that allow. A prompt goes to the terminal, the notch and
WhatsApp at the same moment; the first answer wins and the other two are dismissed.
"""

from __future__ import annotations

import re
import threading
import time
import uuid

TIMEOUT = 60.0

IMPORTANT = re.compile(
    r"(?:\brm\b|\bdel\b|\bremove-item\b|\brmdir\b|\bmove-item\b|\brecycle|\bgit\s+push\s+.*--force|\bgit\s+clean|\bgit\s+reset\s+--hard|"
    r"\bgit\s+checkout\s+--\s|\bformat\b|\bkill\b|\bstop-process\b|\btaskkill\b|"
    r"\bsend\b|\bmailto\b|\bwhatsapp\b|\bsubmit\b|\bpublish\b|\bdeploy\b|\bpay\b|\bcharge\b|\bbuy\b|"
    r"\bclose\b|\bquit\b|\bpip\s+install\b|\bnpm\s+i\b|Install-Package|\bsetx\b)",
    re.I,
)
WRITE_TOOLS = {"write_file", "edit_file", "run_shell", "git"}
ALWAYS_ASK = {"skydive"}


class Approver:
    """One per task. Holds the task's allow and the open prompt, if any."""

    def __init__(self, task: str, ui, hub=None, yolo: bool = False) -> None:
        self.task = task
        self.ui = ui            # cli.render
        self.hub = hub          # bridge client or None (terminal only)
        self.yolo = yolo
        self.answered = False   # the task's one allow has been given
        self.open: dict | None = None
        self._lock = threading.Lock()

    # --- policy ---------------------------------------------------------
    def important(self, name: str, args: dict) -> bool:
        if name in ALWAYS_ASK:
            return True
        blob = " ".join(str(v) for v in (args or {}).values())
        if name == "git" and str(args.get("op", "")).lower() == "push":
            return True
        return bool(IMPORTANT.search(blob)) or bool(IMPORTANT.search(name))

    def policy(self, name: str, args: dict) -> str:
        """'auto' (no prompt), 'ask', or 'deny' (plan mode)."""
        from . import tools
        if name in tools.READ_ONLY:
            return "auto"
        if self.open is not None or name not in WRITE_TOOLS and name != "skydive":
            pass
        important = self.important(name, args)
        if important or not self.answered:
            if self.yolo and not important and name in WRITE_TOOLS:
                return "auto"
            return "ask"
        return "auto"

    # --- asking ---------------------------------------------------------
    def ask(self, question: str, reason: str = "") -> bool:
        """Ask everywhere at once. True on allow, False on deny, timeout or interrupt."""
        prompt_id = uuid.uuid4().hex[:8]
        self.ui.ask_line(question, reason)
        outcome: list[bool] = []
        done = threading.Event()

        def settle(ok: bool) -> None:
            with self._lock:
                if done.is_set():
                    return
                done.set()
                outcome.append(bool(ok))
                self.open = None
            self.answered = self.answered or bool(ok)
            local = ok
            self.ui.out((self.ui.green("  allowed") if local else self.ui.yellow("  denied")) + self.ui.dim(" · "))
            if self.hub is not None:
                self.hub.dismiss(prompt_id, local)      # clears the notch and WhatsApp

        with self._lock:
            self.open = {"id": prompt_id, "settle": settle}
        if self.hub is not None:
            # the notch and WhatsApp are asked by the app; their answers call settle()
            self.hub.ask(prompt_id, question, reason, settle)
        started = time.monotonic()
        while not done.wait(0.25):
            if time.monotonic() - started > TIMEOUT:
                settle(False)
                self.ui.out(self.ui.yellow(f"  no answer in {int(TIMEOUT)}s, treated as deny"))
                break
        return bool(outcome and outcome[0])

    def answer_here(self, ok: bool) -> bool:
        """An /allow or /deny typed in this terminal. False when nothing is open."""
        with self._lock:
            prompt = self.open
        if not prompt:
            return False
        prompt["settle"](ok)
        return True

    def interrupt(self) -> None:
        with self._lock:
            prompt = self.open
        if prompt:
            prompt["settle"](False)


class Plan(Approver):
    """Read-only until the plan is approved; then it behaves like a normal task."""

    def __init__(self, *a, **kw) -> None:
        super().__init__(*a, **kw)
        self.planning = True

    def policy(self, name: str, args: dict) -> str:
        from . import tools
        if self.planning and name not in tools.READ_ONLY:
            return "deny"
        return super().policy(name, args)

    def approve_plan(self) -> None:
        self.planning = False


def outside_allowed(path: str) -> str:
    return f"outside the start folder: {path}"
