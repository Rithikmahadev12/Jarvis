"""Offline tests for the terminal agent. Run: python -m jarvis_cat.cli.test_cli"""

from __future__ import annotations

import io
import json
import os
import pathlib
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from unittest import mock as _mock

from . import agent as agent_mod, approve, session as session_mod, tools as tools_mod
from .. import bridge as bridge_mod


class FakeUI:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.asks = 0

    def ask_line(self, question: str, reason: str = "") -> None:
        self.asks += 1
        self.lines.append(question)

    def out(self, text: str = "") -> None:
        self.lines.append(text)

    def green(self, t):
        return t

    def yellow(self, t):
        return t

    def red(self, t):
        return t

    def blue(self, t):
        return t

    def dim(self, t):
        return t


class UIAware(FakeUI):
    """Answers asks immediately from a script, recording them."""

    def __init__(self, answers=None) -> None:
        super().__init__()
        self.answers = list(answers or [])
        self.asked: list[tuple[str, str]] = []


class ScriptedApprover(approve.Plan):
    """Approve/deny without waiting on a real user."""

    def __init__(self, task, answers=None, yolo=False, planning=False) -> None:
        self.ui = FakeUI()
        super().__init__(task, self.ui, None, yolo)
        self.planning = planning
        self.script = list(answers or [])
        self.asked: list[tuple[str, str]] = []

    def ask(self, question: str, reason: str = "") -> bool:
        self.asked.append((question, reason))
        verdict = self.script.pop(0) if self.script else False
        self.answered = self.answered or verdict
        return verdict


class FakeModel:
    def __init__(self, turns) -> None:
        self.turns = list(turns)
        self.calls = 0

    def ask(self, messages, specs):
        self.calls += 1
        return self.turns.pop(0) if self.turns else ("done", [], "")

    def vision(self):
        return False

    def describe(self, paths):
        return ""


class FakeHub:
    def __init__(self, usable=True) -> None:
        self.usable = usable
        self.goals: list[str] = []

    def skydive(self, goal, expect, on_line):
        self.goals.append(goal)
        on_line("opened chrome")
        return "chrome is open"

    def stop(self):
        pass

    def answer(self, *_a):
        pass


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tempfile.mkdtemp(prefix="jarvis-cli-")
        self.tools = tools_mod.Tools(self.root)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, name: str, text: str) -> pathlib.Path:
        path = pathlib.Path(self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class DiffTests(Base):
    def test_denied_edit_keeps_file(self) -> None:
        path = self.write("a.py", "one\nvalue = 1\nthree\n")
        before = path.read_bytes()
        ag = agent_mod.Agent("edit", self.root, ScriptedApprover("t", [False]), FakeModel([]), None)
        out = ag.run_tool("edit_file", {"path": "a.py", "old": "value = 1", "new": "value = 2"})
        self.assertTrue(out.startswith("failed"))
        self.assertEqual(path.read_bytes(), before)

    def test_allowed_edit_writes(self) -> None:
        path = self.write("a.py", "one\nvalue = 1\nthree\n")
        ag = agent_mod.Agent("edit", self.root, ScriptedApprover("t", [True]), FakeModel([]), None)
        out = ag.run_tool("edit_file", {"path": "a.py", "old": "value = 1", "new": "value = 2"})
        self.assertTrue(out.startswith("ok"))
        self.assertEqual(path.read_text(encoding="utf-8"), "one\nvalue = 2\nthree\n")

    def test_ambiguous_snippet_refused(self) -> None:
        self.write("a.py", "x = 1\nx = 1\n")
        ag = agent_mod.Agent("edit", self.root, ScriptedApprover("t", [True]), FakeModel([]), None)
        out = ag.run_tool("edit_file", {"path": "a.py", "old": "x = 1", "new": "x = 2"})
        self.assertTrue(out.startswith("failed"))
        self.assertIn("2 times", out)

    def test_replace_all(self) -> None:
        path = self.write("a.py", "x = 1\nx = 1\n")
        ag = agent_mod.Agent("edit", self.root, ScriptedApprover("t", [True]), FakeModel([]), None)
        ag.run_tool("edit_file", {"path": "a.py", "old": "x = 1", "new": "x = 2", "replace_all": True})
        self.assertEqual(path.read_text(encoding="utf-8"), "x = 2\nx = 2\n")


class OutsideTests(Base):
    def test_outside_needs_allow(self) -> None:
        other = pathlib.Path(tempfile.mkdtemp(prefix="jarvis-out-"))
        try:
            target = other / "x.txt"
            target.write_text("a\n", encoding="utf-8")
            ag = agent_mod.Agent("edit", self.root, ScriptedApprover("t", [False]), FakeModel([]), None)
            out = ag.run_tool("edit_file", {"path": str(target), "old": "a", "new": "b"})
            self.assertTrue(out.startswith("failed"))
            self.assertEqual(target.read_text(encoding="utf-8"), "a\n")
            ag2 = agent_mod.Agent("edit", self.root, ScriptedApprover("t", [True, True]), FakeModel([]), None)
            out2 = ag2.run_tool("edit_file", {"path": str(target), "old": "a", "new": "b"})
            self.assertTrue(out2.startswith("ok"), out2)
            self.assertEqual(target.read_text(encoding="utf-8"), "b\n")
        finally:
            shutil.rmtree(other, ignore_errors=True)

    def test_traversal_blocked(self) -> None:
        with self.assertRaises(tools_mod.Outside):
            self.tools.resolve("../../etc/hosts")


class PolicyTests(Base):
    def test_reads_never_ask(self) -> None:
        self.write("a.py", "x\n")
        ap = ScriptedApprover("t")
        ag = agent_mod.Agent("t", self.root, ap, FakeModel([]), None)
        ag.run_tool("read_file", {"path": "a.py"})
        ag.run_tool("grep", {"pattern": "x"})
        self.assertEqual(ap.asked, [])

    def test_one_allow_covers_the_task(self) -> None:
        self.write("a.py", "x\n")
        self.write("b.py", "y\n")
        ap = ScriptedApprover("t", [True])
        ag = agent_mod.Agent("t", self.root, ap, FakeModel([]), None)
        ag.run_tool("write_file", {"path": "a.py", "content": "x2\n"})
        ag.run_tool("write_file", {"path": "b.py", "content": "y2\n"})
        self.assertEqual(len(ap.asked), 1)

    def test_important_still_asks_after_allow(self) -> None:
        self.write("a.py", "x\n")
        ap = ScriptedApprover("t", [True, True])
        ag = agent_mod.Agent("t", self.root, ap, FakeModel([]), None)
        ag.run_tool("write_file", {"path": "a.py", "content": "x2\n"})
        ag.run_tool("run_shell", {"command": "Remove-Item old.txt"})
        self.assertEqual(len(ap.asked), 2)
        self.assertIn("important", ap.asked[1][1])

    def test_important_words(self) -> None:
        ap = approve.Approver("t", FakeUI(), None)
        for cmd in ("git push --force origin main", "Remove-Item x", "send the email", "pay the bill",
                    "pip install requests", "taskkill /im notepad.exe"):
            self.assertTrue(ap.important("run_shell", {"command": cmd}), cmd)
        self.assertFalse(ap.important("run_shell", {"command": "dir"}))

    def test_yolo_still_asks_important(self) -> None:
        self.write("a.py", "x\n")
        ap = ScriptedApprover("t", [False])
        ap.yolo = True
        ag = agent_mod.Agent("t", self.root, ap, FakeModel([]), None)
        ag.run_tool("run_shell", {"command": "Remove-Item x.txt"})
        self.assertEqual(len(ap.asked), 1)

    def test_yolo_skips_routine_write(self) -> None:
        self.write("a.py", "x\n")
        ap = ScriptedApprover("t", [])
        ap.yolo = True
        ag = agent_mod.Agent("t", self.root, ap, FakeModel([]), None)
        ag.run_tool("write_file", {"path": "a.py", "content": "y\n"})
        self.assertEqual(ap.asked, [])

    def test_plan_mode_holds_writes(self) -> None:
        self.write("a.py", "x\n")
        ap = ScriptedApprover("t", [True], planning=True)
        ag = agent_mod.Agent("t", self.root, ap, FakeModel([]), None)
        out = ag.run_tool("write_file", {"path": "a.py", "content": "y\n"})
        self.assertTrue(out.startswith("failed"))
        self.assertEqual((pathlib.Path(self.root) / "a.py").read_text(encoding="utf-8"), "x\n")
        ap.approve_plan()
        out2 = ag.run_tool("write_file", {"path": "a.py", "content": "y\n"})
        self.assertTrue(out2.startswith("ok"))


class SkydiveTests(Base):
    def test_gui_goal_reaches_skydive(self) -> None:
        model = FakeModel([
            ("", [{"name": "skydive", "args": {"goal": "open chrome and sign in", "expect": "chrome open"}}], ""),
            ("done", [], ""),
        ])
        ap = ScriptedApprover("t", [True])
        hub = FakeHub()
        ag = agent_mod.Agent("t", self.root, ap, model, None, hub)
        history = []
        text, calls, _err = ag.step(history)
        for call in calls:
            ag.run_tool(call["name"], call["args"])
        self.assertEqual(hub.goals, ["open chrome and sign in"])

    def test_no_hub_is_a_clean_failure(self) -> None:
        ap = ScriptedApprover("t", [])
        ag = agent_mod.Agent("t", self.root, ap, FakeModel([]), None, None)
        out = ag.run_tool("skydive", {"goal": "open chrome"})
        self.assertTrue(out.startswith("failed"))
        self.assertIn("not running", out)

    def test_skydive_always_asks(self) -> None:
        ap = ScriptedApprover("t", [False])
        ap.answered = True
        ag = agent_mod.Agent("t", self.root, ap, FakeModel([]), None, FakeHub())
        ag.run_tool("skydive", {"goal": "open chrome"})
        self.assertEqual(len(ap.asked), 1)


class SessionTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="jarvis-sess-")
        self.old = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = self.tmp

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)
        if self.old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = self.old
        super().tearDown()

    def test_resume_reloads(self) -> None:
        sess = session_mod.Session(None, self.root)
        sess.turn("user", "fix the thing")
        sess.turn("assistant", "on it")
        found = session_mod.resolve(sess.id[:12])
        self.assertIsNotNone(found)
        self.assertEqual(found.history()[-1]["content"], "on it")
        self.assertEqual(found.cwd, self.root)

    def test_compact_note(self) -> None:
        note = agent_mod.compact_note([{"role": "user", "content": "edit a.py and b.py"}])
        self.assertIn("edit a.py", note)
        self.assertIn("a.py", note)


class FanOutTests(unittest.TestCase):
    """One ask, three places; the first answer wins, the second is ignored."""

    def setUp(self) -> None:
        self.ui = UIAware()

    def test_first_answer_wins(self) -> None:
        seen = {}
        ap = approve.Approver("t", self.ui, None)

        class Hub:
            usable = True

            def ask(self, prompt_id, question, reason, settle):
                seen["id"] = prompt_id
                threading.Thread(target=settle, args=(True,), daemon=True).start()

            def dismiss(self, prompt_id, ok):
                seen["dismissed"] = (prompt_id, ok)

        ap.hub = Hub()
        self.assertTrue(ap.ask("write a.py", "part of this task"))
        self.assertEqual(seen["dismissed"], (seen["id"], True))
        self.assertEqual(self.ui.asks, 1)                          # terminal saw it once
        self.assertFalse(ap.answer_here(False))                    # nothing open any more

    def test_terminal_answer_resolves(self) -> None:
        ap = approve.Approver("t", self.ui, None)
        box = {}

        def runner():
            box["ok"] = ap.ask("write a.py", "")

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        for _ in range(50):
            if ap.answer_here(True):
                break
            threading.Event().wait(0.02)
        thread.join(2)
        self.assertTrue(box.get("ok"))

    def test_deny_leaves_task_unallowed(self) -> None:
        ap = approve.Approver("t", self.ui, None)

        class Hub:
            usable = True

            def ask(self, prompt_id, question, reason, settle):
                settle(False)

            def dismiss(self, *a):
                pass

        ap.hub = Hub()
        self.assertFalse(ap.ask("write a.py", ""))
        self.assertFalse(ap.answered)


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.mkdtemp(prefix="jarvis-br-")
        cls.old = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = cls.tmp
        cls.srv = bridge_mod.BridgeServer(0)
        cls.port = cls.srv.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        if cls.old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = cls.old

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def test_binds_loopback_only(self) -> None:
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")

    def test_token_required(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(self.url("/info"), timeout=5)
        self.assertEqual(caught.exception.code, 401)

    def test_wrong_token(self) -> None:
        req = urllib.request.Request(self.url("/info"), headers={"x-jarvis-token": "nope"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(caught.exception.code, 401)

    def test_right_token(self) -> None:
        req = urllib.request.Request(self.url("/info"), headers={"x-jarvis-token": self.srv.token})
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(json.loads(resp.read())["app"], "jarvis")

    def test_token_file_written(self) -> None:
        data = json.loads(bridge_mod.token_path().read_text(encoding="utf-8"))
        self.assertEqual(data["port"], self.port)

    def test_answer_reaches_the_waiter(self) -> None:
        got = {}
        thread = threading.Thread(target=lambda: got.update(
            ok=json.loads(urllib.request.urlopen(urllib.request.Request(
                self.url("/ask"), data=json.dumps({"id": "abc12345", "question": "q"}).encode(),
                headers={"x-jarvis-token": self.srv.token, "content-type": "application/json"},
            ), timeout=10).read())["ok"]), daemon=True)
        thread.start()
        for _ in range(100):
            if "abc12345" in self.srv.pending:
                break
            threading.Event().wait(0.02)
        self.srv.answer("abc12345", True)
        thread.join(5)
        self.assertTrue(got.get("ok"))


class SchemaTests(unittest.TestCase):
    def test_specs_are_well_formed(self) -> None:
        for spec in tools_mod.specs():
            self.assertTrue(spec["name"])
            self.assertEqual(spec["parameters"]["type"], "object")
            self.assertIsInstance(spec["parameters"]["required"], list)


def run() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromModule(__import__(__name__, fromlist=["x"]))
    stream = io.StringIO()
    with redirect_stdout(stream):
        result = unittest.TextTestRunner(verbosity=1).run(suite)
    print(stream.getvalue()[-4000:])
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(run())


class ModelRouteTests(unittest.TestCase):
    """The brain order and the vision latch."""

    def setUp(self) -> None:
        from jarvis_cat.cli import model as model_mod

        self.mod = model_mod
        self.seen: list[str] = []
        self.root = tempfile.mkdtemp(prefix="cli-model-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.env = _mock.patch.dict(os.environ, {"INFERWAY_API_KEY": "nv-infer-1",
                                           "NVIDIA_API_KEY": "nv-nvidia-1",
                                           "GEMINI_API_KEY": "g-1"}, clear=False)
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()

    def _fake(self, failing: dict[str, int] | None = None, bad_keys: tuple[str, ...] = ()):
        failing = failing or {}

        def post(url, key, payload, header="authorization"):
            self.seen.append(url)
            if key in bad_keys:
                raise self.mod.ModelError("HTTP 401: API key not valid", 401)
            for tier, status in failing.items():
                if tier in url:
                    raise self.mod.ModelError(f"HTTP {status}: nope", status)
            return {"choices": [{"message": {"content": "ok", "tool_calls": []}}]}
        return post

    def test_inferway_is_tried_first(self) -> None:
        model = self.mod.Model()
        model._post = self._fake()
        text, calls, error = model.ask([{"role": "user", "content": "hi"}], [])
        self.assertEqual((text, calls, error), ("ok", [], ""))
        self.assertIn("inferway.ai", self.seen[0])

    def _stub_gemini(self, model):
        """The vendor call needs httpx, which this box has not got."""
        def fake(messages, specs, key):
            data = model._post("https://generativelanguage.googleapis.com/v1beta/x", key, {})
            return data["choices"][0]["message"]["content"], []
        model._gemini = fake

    def _only_one_gemini_key(self) -> None:
        """A checkout .env carries numbered keys of its own; the test sets its own."""
        for slot in ("", "2", "3", "4", "5", "6", "7", "8", "9"):
            for env in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
                os.environ.pop(env + slot, None)
        os.environ["GEMINI_API_KEY"] = "g-1"

    def test_rejected_key_is_burnt_and_the_tier_with_it(self) -> None:
        model = self.mod.Model("gemini")
        self._only_one_gemini_key()
        model._post = self._fake({"inferway": 429, "nvidia": 429}, bad_keys=("g-1",))
        self._stub_gemini(model)
        model.ask([{"role": "user", "content": "hi"}], [])   # g-1 dies, nvidia answers
        self.assertIn("g-1", model.dead_keys)
        self.assertIn("gemini", model.dead)
        self.assertFalse(model.vision())
        before = len(self.seen)
        model.ask([{"role": "user", "content": "again"}], [])
        self.assertFalse(any("generativelanguage" in u for u in self.seen[before:]))

    def test_a_second_gemini_key_takes_over_from_a_dead_one(self) -> None:
        self._only_one_gemini_key()
        os.environ["GEMINI_API_KEY2"] = "g-2"
        model = self.mod.Model("gemini")
        model._post = self._fake({"inferway": 429, "nvidia": 429}, bad_keys=("g-1",))
        self._stub_gemini(model)
        text, _calls, error = model.ask([{"role": "user", "content": "hi"}], [])
        self.assertEqual((text, error), ("ok", ""))
        self.assertNotIn("gemini", model.dead)
        self.assertTrue(model.vision())                      # g-2 is still good

    def test_falls_through_to_nvidia_when_inferway_is_out(self) -> None:
        model = self.mod.Model()
        model._post = self._fake({"inferway": 429})
        text, _calls, _error = model.ask([{"role": "user", "content": "hi"}], [])
        self.assertEqual(text, "ok")
        self.assertTrue(any("nvidia" in u for u in self.seen))

    def test_describe_needs_a_vision_key(self) -> None:
        model = self.mod.Model()
        model.dead["gemini"] = "HTTP 401"
        self.assertEqual(model.describe(["/nonexistent.png"]), "")
        self.assertTrue(self.mod.Model("x").vision())

    def test_describe_posts_the_picture(self) -> None:
        shot = Path(self.root) / "shot.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n fake")
        model = self.mod.Model()
        model._post = lambda url, key, payload, header="authorization": (
            self.seen.append(url) or {"candidates": [{"content": {"parts": [{"text": "chrome, sign-in page"}]}}]})
        self.assertEqual(model.describe([str(shot)]), "chrome, sign-in page")
        self.assertIn("generateContent", self.seen[0])

    def test_screenshots_finds_the_report_paths(self) -> None:
        shot = Path(self.root) / "a.png"
        shot.write_bytes(b"x")
        got = agent_mod._screenshots(Path(self.root), "took a.png and nope.png")
        self.assertEqual(got, [str(shot)])
