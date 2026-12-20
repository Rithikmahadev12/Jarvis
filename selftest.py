"""Headless checks for task mode. Everything here runs on Linux without pyautogui.

    python3 selftest.py            # all checks
    python3 selftest.py detector   # one group
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

RESULTS: list[tuple[str, bool, str]] = []


def check(name):
    def deco(fn):
        fn._check_name = name
        return fn

    return deco


def record(name, ok, detail=""):
    RESULTS.append((name, ok, detail))


# --------------------------------------------------------------------- schema


@check("profile schema rejects a bad profile by field")
def t_schema_reject():
    from tools import schema_lite

    bad = json.loads((HERE / "profiles/scramjet/profile.json").read_text())
    del bad["caps"]
    bad["steps"] = ["plan", "nonsense", "deploy"]
    bad["adapters"]["deploy"]["kind"] = "noop"
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "bad.json"
        p.write_text(json.dumps(bad))
        try:
            schema_lite.load_profile(str(p), str(HERE / "profiles/_schema.json"))
        except schema_lite.SchemaError as exc:
            text = " | ".join(exc.errors)
            return ("missing required field 'caps'" in text and "$.steps[1]" in text and "$.adapters.deploy" in text), text[:220]
    return False, "no error raised"


@check("both shipped profiles validate")
def t_schema_accept():
    from tools import schema_lite

    for name in ("scramjet", "sandbox-static"):
        schema_lite.load_profile(
            str(HERE / f"profiles/{name}/profile.json"), str(HERE / "profiles/_schema.json")
        )
    return True, "scramjet + sandbox-static valid"


# --------------------------------------------------------------------- survey


@check("survey respects its caps and still flags what bites")
def t_survey_caps():
    import survey

    with tempfile.TemporaryDirectory() as td:
        rm = survey.survey(HERE / "fixtures/bigrepo", td)
        assert rm["truncated"], f"4200-file fixture should truncate (saw {rm['counts']['files_seen']})"
        assert rm["counts"]["files_seen"] <= survey.MAX_FILES
        assert rm["counts"]["bytes_read"] <= survey.MAX_BYTES
        joined = json.dumps(rm)
        for needle in (".github/workflows/deploy.yml", "package-lock.json", "render.yaml"):
            assert needle in joined, f"survey missed {needle}"
        brief = Path(td, "brief.md").read_text()
        assert "Truncated" in brief and "deploy.yml" in brief
        return True, f"{rm['counts']['files_seen']} files, capped, 3 risk kinds flagged"


# ----------------------------------------------------------------- patchguard


@check("patchguard refuses out-of-scope and frozen edits")
def t_guard():
    from tools import patchguard

    profile = json.loads((HERE / "profiles/scramjet/profile.json").read_text())
    r1 = patchguard.audit(profile, ["README.md"], ["README.md"])
    r2 = patchguard.audit(profile, ["packages/controller/lib/x.js"], ["packages/controller/lib/x.js"])
    r3 = patchguard.audit(profile, ["app.js"], ["app.js", "docs/notes.md"])
    r4 = patchguard.audit(profile, ["package-lock.json"], ["package-lock.json"])
    ok = (
        any("out of scope" in x for x in r1)
        and any("frozen" in x for x in r2)
        and any("undeclared" in x for x in r3)
        and any("lockfile-only" in x for x in r4)
    )
    clean = patchguard.audit(profile, ["app.js"], ["app.js"])
    return ok and clean == [], f"{len(r1)+len(r2)+len(r3)+len(r4)} refusals, clean set passes"


@check("a refusal is raised, not swallowed")
def t_guard_raises():
    from tools import patchguard

    profile = json.loads((HERE / "profiles/scramjet/profile.json").read_text())
    try:
        patchguard.assert_clean(profile, ["README.md"], ["README.md"])
    except patchguard.Refusal as exc:
        return "frozen" in str(exc) or "out of scope" in str(exc), str(exc).splitlines()[0]
    return False, "no Refusal"


# ------------------------------------------------------------------- detector


@check("detector separates the three failure modes")
def t_detect():
    import adapters.detect as detect

    profile = json.loads((HERE / "profiles/scramjet/profile.json").read_text())

    class Ctx:
        pass

    ctx = Ctx()
    ctx.profile = profile
    d = detect.DetectRules({"kind": "rules"}, ctx)

    block = Path("fixtures/blocks/lightspeed.html").read_text()
    zaka = Path("fixtures/blocks/zakaon.html").read_text()
    dns = Path("fixtures/blocks/dns.html").read_text()
    clean = Path("fixtures/blocks/clean.html").read_text()

    a = d.classify(block, 200, "https://jarvisosasf-9k2m4q.kxcdn.com/")
    b = d.classify(zaka, 200, "https://zakaon.top/")
    c = d.classify(dns, 200, "https://jarvisosasf-x.kxcdn.com/")
    e = d.classify("<html>nope</html>", 403, "https://jarvis-os-48qr.onrender.com/")
    f = d.classify(clean, 200, "https://jarvisosasf-x.kxcdn.com/")
    ok = (a["class"], b["class"], c["class"], e["class"]) == (
        "policy_block", "policy_block", "dns_refused", "origin_403"
    ) and f["class"] == "clean"
    return ok, f"{a['class']}/{b['class']}/{c['class']}/{e['class']}/{f['class']}"


# ------------------------------------------------------------------------ hold


@check("50 injected moves + 20 keypresses trip nothing")
def t_hold_quiet():
    from hold import Hold

    profile = {"hold": {"enabled": True}}
    h = Hold(profile, None)
    holds = 0
    for i in range(70):
        h.note_synthetic()          # wall clock, like the real injector
        if h.observe("move" if i % 3 else "key") == "held":
            holds += 1
        time.sleep(0.006)
    return holds == 0, f"{holds} holds"


@check("real input holds, 60s idle resumes, tray releases")
def t_hold_trip():
    from hold import Hold, tray_toggle

    h = Hold({"hold": {"enabled": True}}, None)
    t0 = time.time()
    h.note_synthetic()
    tripped = h.observe("move", t0 + 5.0)
    still = h.observe("move", t0 + 6.0)
    h.tick(t0 + 60.0)
    mid = h.held
    h.tick(t0 + 130.0)
    auto = not h.held
    h.observe("move", t0 + 140.0)
    tray_toggle(h)()
    return tripped == "held" and still is None and mid and auto and not h.held, "hold/auto/tray all behaved"


@check("a cursor-needing step waits instead of clicking")
def t_hold_waits():
    from hold import Hold

    h = Hold({"hold": {"enabled": True}}, None)
    h.observe("move")
    done = {}

    def worker():
        done["blocked"] = h.wait_if_held(reason="click")

    th = threading.Thread(target=worker)
    th.start()
    time.sleep(0.3)
    done["still_held"] = th.is_alive()
    h.release("test")
    th.join(timeout=2)
    return bool(done.get("still_held")) and done.get("blocked") is True, "waited, then proceeded"


# --------------------------------------------------------------------- overlay


@check("overlay is hit-test transparent")
def t_overlay():
    import overlay

    flags = overlay.WS_EX_LAYERED | overlay.WS_EX_TRANSPARENT | overlay.WS_EX_TOPMOST
    plain = overlay.WS_EX_LAYERED | overlay.WS_EX_TOPMOST
    return overlay.click_through_ok(flags) and not overlay.click_through_ok(plain), "TRANSPARENT|LAYERED required"


# ---------------------------------------------------------------------- engine


def make_repo(td: Path) -> Path:
    repo = td / "repo"
    shutil.copytree(HERE / "fixtures/sandbox", repo)
    git = ["git", "-C", str(repo)]
    subprocess.run(git + ["init", "-q"], check=True)
    subprocess.run(git + ["config", "user.email", "t@t"], check=True)
    subprocess.run(git + ["config", "user.name", "t"], check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "init"], check=True)
    return repo


@check("brief gate holds an unapproved repo before any patch")
def t_brief_gate():
    with tempfile.TemporaryDirectory() as td:
        home = Path(td) / "home"
        os.environ["JARVIS_HOME"] = str(home)
        for mod in list(sys.modules):
            if mod in ("taskmode", "hold", "survey"):
                del sys.modules[mod]
        import taskmode

        repo = make_repo(Path(td))
        before = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout
        eng = taskmode.Engine(HERE / "profiles/sandbox-static/profile.json")
        eng.profile["repo_path"] = str(repo)
        eng.ctx.profile["repo_path"] = str(repo)
        eng.start()
        after = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout
        ok = eng.state["state"] == "awaiting_brief" and before == after
        brief = Path(eng.state["brief"]).exists()
        return ok and brief, f"state={eng.state['state']}, brief written={brief}"


@check("second profile runs a full cycle with no engine edit")
def t_second_profile():
    with tempfile.TemporaryDirectory() as td:
        os.environ["JARVIS_HOME"] = str(Path(td) / "home")
        for mod in ("taskmode", "hold"):
            sys.modules.pop(mod, None)
        import taskmode

        repo = make_repo(Path(td))
        profile = json.loads((HERE / "profiles/sandbox-static/profile.json").read_text())
        profile["brief_approved"] = True
        p = Path(td) / "profile.json"
        p.write_text(json.dumps(profile))
        # schema lives next to the profiles dir, so keep the copy in-tree
        shutil.copy(p, HERE / "profiles/sandbox-static/_tmp_profile.json")

        eng = taskmode.Engine(HERE / "profiles/sandbox-static/_tmp_profile.json")
        eng.profile["repo_path"] = str(repo)
        eng.ctx.profile["repo_path"] = str(repo)
        eng.state["brief_approved"] = True
        eng.start()

        log = Path(eng.log_file).read_text()
        commits = subprocess.run(
            ["git", "-C", str(repo), "rev-list", "--count", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
        Path(HERE / "profiles/sandbox-static/_tmp_profile.json").unlink(missing_ok=True)
        ok = (
            eng.state["state"] in ("done", "capped")
            and eng.state["clean_runs"] >= 1
            and "push disabled" in log
            and "audit" in log
            and int(commits) >= 2
        )
        return ok, f"state={eng.state['state']} clean={eng.state['clean_runs']} commits={commits}"


@check("kill mid-cycle, resume, continues at the same step")
def t_resume():
    with tempfile.TemporaryDirectory() as td:
        home = Path(td) / "home"
        # profile needs the schema next door, so run it from a temp profile dir inside profiles/
        shutil.rmtree(HERE / "profiles/_tmp_resume", ignore_errors=True)
        (HERE / "profiles/_tmp_resume").mkdir(parents=True)
        profile = json.loads((HERE / "profiles/sandbox-static/profile.json").read_text())
        profile["brief_approved"] = True
        profile["verify"]["build"] = ["sleep 1", "sleep 1", "sleep 1", "sleep 1"]
        (HERE / "profiles/_tmp_resume/profile.json").write_text(json.dumps(profile))

        repo = make_repo(Path(td))
        env = dict(os.environ, JARVIS_HOME=str(home))
        state_file = home / "state" / "sandbox-static.json"

        proc = subprocess.Popen(
            [sys.executable, str(HERE / "taskmode.py"), "run", "--profile",
             str(HERE / "profiles/_tmp_resume/profile.json"), "--repo", str(repo)],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 15
        step = 0
        while time.time() < deadline:
            if state_file.exists():
                try:
                    step = json.loads(state_file.read_text()).get("step_index", 0)
                except json.JSONDecodeError:
                    step = 0
                if step >= 2:
                    break
            time.sleep(0.1)
        proc.kill()
        proc.wait()
        first_cycle = json.loads(state_file.read_text())["cycle"]

        res = subprocess.run(
            [sys.executable, str(HERE / "taskmode.py"), "resume", "--profile",
             str(HERE / "profiles/_tmp_resume/profile.json"), "--repo", str(repo)],
            env=env, capture_output=True, text=True, timeout=90,
        )
        final = json.loads(state_file.read_text())
        shutil.rmtree(HERE / "profiles/_tmp_resume", ignore_errors=True)
        resumed_same_cycle = final["cycle"] == first_cycle
        return (
            final["state"] in ("done", "capped")
            and resumed_same_cycle
            and "resuming at cycle" in (res.stdout + res.stderr)
        ), f"killed at step {step} cycle {first_cycle}; final state {final['state']}"


# ------------------------------------------------------------------------ meta


@check("every .py compiles and the notify route parses")
def t_syntax():
    files = [p for p in HERE.rglob("*.py") if "__pycache__" not in p.parts]
    bad = []
    for f in files:
        r = subprocess.run([sys.executable, "-m", "py_compile", str(f)], capture_output=True, text=True)
        if r.returncode:
            bad.append(f"{f.name}: {r.stderr.strip().splitlines()[-1]}")
    node = subprocess.run(["node", "--check", str(HERE / "routes/notify.js")], capture_output=True, text=True)
    if node.returncode:
        bad.append("notify.js: " + node.stderr.strip().splitlines()[-1])
    return not bad, f"{len(files)} py + 1 js" if not bad else " | ".join(bad[:4])


# ----------------------------------------------------------- password + notify


@check("a spoken password beats the profile and the file")
def t_password_sources():
    from adapters.test import resolve_credential
    from taskmode import password_from

    cred = {"value": "fromprofile"}
    assert resolve_credential(cred, {"site_password": "spoken"}) == ("spoken", "task")
    assert resolve_credential(cred, {}) == ("fromprofile", "profile")
    assert resolve_credential({}, {}) == ("", "none")
    assert password_from("put the site password when it asks which is s3f6gs467kf9") == "s3f6gs467kf9"
    assert password_from("the site password is abc12345 ok") == "abc12345"
    assert password_from("no secret here") == ""


@check("notify finds an existing sender instead of inventing one")
def t_notify_discovery():
    from adapters import notify as n

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "server.js").write_text("app.post('/api/text', h)\n")
        (root / "wa_tools.py").write_text("def send_whatsapp(text):\n    return True\n")
        found = n.discover(root)
        assert found["python"]["func"] == "send_whatsapp", found
        assert found["route"]["path"] == "/api/text", found
        assert found["python"] is None or "wa_tools" in found["python"]["file"]
        empty = n.discover(root / "nope")
        assert empty["python"] is None and empty["scanned"] == 0


def main(only=None):
    tests = [t_syntax, t_schema_reject, t_schema_accept, t_survey_caps, t_guard, t_guard_raises,
             t_detect, t_hold_quiet, t_hold_trip, t_hold_waits, t_overlay, t_brief_gate,
             t_second_profile, t_resume]
    for fn in tests:
        name = fn._check_name
        if only and only not in name and only not in fn.__name__:
            continue
        try:
            ok, detail = fn()
        except Exception:  # noqa: BLE001
            ok, detail = False, traceback.format_exc().splitlines()[-1][:200]
        record(name, ok, detail)
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if not ok else ""))

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n{passed}/{len(RESULTS)} passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else None))
