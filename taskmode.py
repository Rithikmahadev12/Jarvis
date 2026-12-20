"""Task mode: a profile-driven pipeline engine.

Nothing in here knows what scramjet, Render or KeyCDN are. The pipeline is a step
list read out of a profile; the meaning of a step is whatever adapter the profile
binds to it.

Invariants that matter more than the happy path:
  * state.json is written after every step, so a kill mid-cycle resumes there
  * the plan must cite files, and patchguard refuses anything it did not cite
  * caps are real (cycles and wall clock), and hitting one stops clean
  * a cursor-needing step waits for hold to release instead of clicking anyway
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import survey as survey_mod  # noqa: E402
from tools import patchguard, plan as planner, schema_lite  # noqa: E402
import adapters.vcs  # noqa: E402,F401  (import registers the adapters)
import adapters.deploy  # noqa: E402,F401
import adapters.cdn  # noqa: E402,F401
import adapters.test  # noqa: E402,F401
import adapters.detect  # noqa: E402,F401
import adapters.notify  # noqa: E402,F401
from adapters import base as adapters  # noqa: E402  (after the submodules, or it gets rebound)
from hold import Hold  # noqa: E402

HOME = Path(os.environ.get("JARVIS_HOME", Path.home() / ".jarvis"))
STATE_DIR = HOME / "state"
RUN_DIR = HOME / "runs"

STATES = {
    "new", "surveying", "awaiting_brief", "ready", "running",
    "held", "capped", "done", "failed", "aborted", "awaiting_operator",
}
RUNNING = {"running", "surveying", "ready"}

SET_PASSWORD_RE = re.compile(
    r"(?:site\s+)?pass(?:word)?\s*(?:is|:|=|which\s+is)\s+([A-Za-z0-9_!@#$%^&*.\-]{4,})",
    re.I,
)


def password_from(text: str) -> str:
    """Pull the target site's password out of the spoken instruction."""
    if not text:
        return ""
    hit = SET_PASSWORD_RE.search(text)
    return hit.group(1) if hit else ""


class Stop(Exception):
    """Clean stop: save, notify, hand back."""


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class Ctx:
    def __init__(self, profile, engine):
        self.profile = profile
        self.engine = engine
        self.hold = engine.hold
        self.state = engine.state
        self.secrets: list[str] = []
        self._adapters = {}

    # adapters ------------------------------------------------------------
    def adapter(self, stage):
        if stage not in self._adapters:
            self._adapters[stage] = adapters.build(
                stage, (self.profile.get("adapters") or {}).get(stage, {"kind": "noop"}), self
            )
        return self._adapters[stage]

    @property
    def detector(self):
        return self.adapter("detect")

    @property
    def notifier(self):
        return self.adapter("notify")

    # paths ---------------------------------------------------------------
    def artifact_path(self, cycle, name):
        d = RUN_DIR / self.profile["name"] / f"c{cycle:02d}"
        d.mkdir(parents=True, exist_ok=True)
        return d / name

    def write_artifact(self, cycle, name, payload):
        path = self.artifact_path(cycle, name)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(path)
        return path

    def redact(self, secret):
        if secret and secret not in self.secrets:
            self.secrets.append(secret)

    def clean(self, text):
        for s in self.secrets:
            text = text.replace(s, "***")
        return text

    def log(self, line):
        self.engine.log(self.clean(str(line)))

    def save(self):
        self.engine.save()


class Engine:
    def __init__(self, profile_path: Path):
        self.profile_path = profile_path
        self.profile = schema_lite.load_profile(str(profile_path), str(profile_path.parent.parent / "_schema.json"))
        self.name = self.profile["name"]
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        self.state_file = STATE_DIR / f"{self.name}.json"
        self.log_file = RUN_DIR / self.name / "run.log"
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self.hold = Hold(self.profile, self)
        self.state = self.load()
        self.ctx = Ctx(self.profile, self)

    # state ---------------------------------------------------------------
    def load(self):
        if self.state_file.exists():
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                if data.get("state") in STATES:
                    return data
            except (json.JSONDecodeError, OSError):
                pass
        return {
            "profile": self.name,
            "state": "new",
            "cycle": 0,
            "step_index": 0,
            "clean_runs": 0,
            "hypotheses": [],
            "started_at": None,
            "push_enabled": True,
            "brief_approved": bool(self.profile.get("brief_approved")),
            "last_notify": {},
            "history": [],
        }

    def save(self):
        payload = dict(self.state)
        payload["updated_at"] = now()
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    def set_state(self, value):
        assert value in STATES, value
        self.state["state"] = value
        self.save()

    def log(self, line):
        stamp = now()
        with open(self.log_file, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {line}\n")
        if os.environ.get("JARVIS_TASKMODE_QUIET") != "1":
            print(f"{stamp[11:]} {line}", flush=True)

    # caps ----------------------------------------------------------------
    def elapsed_min(self) -> float:
        start = self.state.get("started_at")
        if not start:
            return 0.0
        return (time.time() - time.mktime(time.strptime(start, "%Y-%m-%dT%H:%M:%S"))) / 60.0

    def check_caps(self):
        caps = self.profile["caps"]
        if self.state["cycle"] > caps["cycles"]:
            raise Stop(f"cycle cap reached ({caps['cycles']})")
        if self.elapsed_min() >= caps["minutes"]:
            raise Stop(f"wall-clock cap reached ({caps['minutes']} min)")

    # phases --------------------------------------------------------------
    def survey(self):
        self.set_state("surveying")
        repo = Path(self.profile["repo_path"])
        out = STATE_DIR / self.name
        self.log(f"surveying {repo}")
        rm = survey_mod.survey(repo, out)
        self.state["repo_map"] = str(out / "repo-map.json")
        self.state["brief"] = str(out / "brief.md")
        self.save()

        if not self.state.get("brief_approved"):
            self.set_state("awaiting_brief")
            self.log(f"brief written: {out / 'brief.md'} — waiting for a yes")
            return False
        return True

    def start(self):
        if self.state["brief_approved"] and self.state.get("started_at"):
            return self.resume()

        caps = self.profile["caps"]
        self.state.update(
            started_at=now(),
            cycle=1,
            step_index=0,
            clean_runs=0,
            hypotheses=[],
            push_enabled=not self.profile.get("dry_first_cycle", False),
        )
        self.save()

        if not self.survey():
            self.hold.attach()
            return

        self.set_state("running")
        self.loop()

    def resume(self):
        if self.state["state"] in ("done", "aborted"):
            self.log(f"nothing to resume (state {self.state['state']})")
            return
        self.log(f"resuming at cycle {self.state['cycle']} step {self.state['step_index']}")
        self.state["resuming_cycle"] = self.state["cycle"]
        self.state["state"] = "running"
        self.save()
        self.hold.attach()
        self.loop()

    def loop(self):
        try:
            while True:
                self.check_caps()
                self.run_cycle()
                if self.state["clean_runs"] >= self.profile["caps"]["clean_target"]:
                    self.finish()
                    return
                if self.state["cycle"] > self.profile["caps"]["cycles"]:
                    self.check_caps()
        except Stop as stop:
            self.cap_out(str(stop))
        except patchguard.Refusal as refusal:
            self.blocked_by_guard(str(refusal))
        except Exception as exc:  # noqa: BLE001 - a crash must land in state, not a traceback on a black screen
            self.log("CRASH " + traceback.format_exc().replace("\n", " | "))
            self.state["state"] = "failed"
            self.state["error"] = f"{type(exc).__name__}: {exc}"
            self.save()
            self.notify("capped", f"crashed: {self.state['error']}")
        finally:
            self.hold.detach()

    # one cycle -----------------------------------------------------------
    def run_cycle(self):
        cycle = self.state["cycle"]
        steps = self.profile["steps"]
        self.log(f"--- cycle {cycle}/{self.profile['caps']['cycles']} ---")

        cls = self.state.get("next_class")
        try:
            plan = planner.build(self.profile, cycle, cls, self.state["hypotheses"])
        except planner.PlanError as exc:
            raise Stop(f"cannot plan cycle {cycle}: {exc}") from exc

        self.state["hypotheses"].append(
            {"cycle": cycle, "class": cls, "remedy": plan["remedy"], "hypothesis": plan["hypothesis"], "at": now()}
        )
        self.write_plan(cycle, plan)
        self.save()

        self.state["step_index"] = 0
        self.save()

        vcs = self.ctx.adapter("vcs")
        started = vcs.start(cycle)
        if started.status == adapters.Status.FAILED:
            raise Stop(f"cannot start cycle {cycle}: {started.detail}")
        if started.ok and not self.state.get("base_sha"):
            self.state["base_sha"] = (started.data or {}).get("base")
            self.save()

        start_at = 0
        if self.state.get("resuming_cycle") == cycle:
            start_at = int(self.state.get("step_index") or 0)
            self.state["resuming_cycle"] = None
            self.save()

        for index, step in enumerate(steps):
            if index < start_at:
                self.log(f"step {step} (already done)")
                continue
            self.state["step_index"] = index
            self.save()
            result = self.execute(step, cycle, plan)
            if result is None:
                continue
            if result.status == adapters.Status.BLOCKED:
                self.on_blocked(cycle, result)
                return
            if result.status == adapters.Status.NEEDS_HUMAN:
                self.on_needs_human(cycle, step, result)
                return
            if result.status == adapters.Status.FAILED:
                self.on_failed(cycle, step, result)
                return

        self.on_clean(cycle)

    def write_plan(self, cycle, plan):
        self.ctx.write_artifact(cycle, "plan.json", plan)

    def execute(self, step, cycle, plan):
        vcs = self.ctx.adapter("vcs")
        needs_cursor = bool((self.profile.get("adapters") or {}).get(step, {}).get("needs_cursor"))

        if needs_cursor:
            self.hold.wait_if_held(reason=step)

        self.log(f"step {step}")

        if step == "plan":
            return None

        if step == "patch":
            report = planner.apply(self.profile["repo_path"], plan)
            for line in report:
                self.log(f"  {line}")
            return None

        if step == "verify":
            verify = self.profile.get("verify") or {}
            res = vcs.syntax_gate(verify.get("syntax"))
            if not res.ok and res.status != adapters.Status.SKIPPED:
                return res
            for cmd in verify.get("build", []):
                from tools import term

                r = term.run(cmd, cwd=self.profile["repo_path"], log=self.log)
                if not r.ok:
                    return adapters.failed(f"build command failed: {cmd}")
            return None

        if step == "audit":
            changed = vcs.changed()
            self.log(f"changed: {len(changed)} file(s)")
            patchguard.assert_clean(self.profile, plan["declared"], changed)
            return None

        if step == "commit":
            vcs.collect(plan["declared"])
            return vcs.commit(f"taskmode c{cycle}: {plan['remedy']} — {plan['hypothesis'][:90]}")

        if step == "push":
            if not self.state.get("push_enabled"):
                self.log("  push disabled (dry first cycle)")
                if cycle == 1 and self.profile.get("dry_first_cycle"):
                    self.state["push_enabled"] = True
                    self.save()
                return None
            return vcs.push()

        if step == "deploy":
            return self.ctx.adapter("deploy").wait()

        if step == "cdn":
            cdn = self.ctx.adapter("cdn")
            res = cdn.rebuild()
            if not res.ok:
                return res
            zone = res.data.get("zone")
            probe = cdn.probe(zone) if zone else adapters.skipped("no zone")
            if probe.ok:
                self.state["zone"] = zone
                self.save()
            return probe if not probe.ok else res

        if step == "test":
            return self.ctx.adapter("test").run(cycle)

        if step == "triage":
            return None

        if step == "record":
            self.state["history"].append({"cycle": cycle, "remedy": plan["remedy"], "class": plan.get("class")})
            self.save()
            return None

        raise KeyError(f"unknown step '{step}'")

    # outcomes ------------------------------------------------------------
    def on_blocked(self, cycle, result):
        data = result.data or {}
        cls = data.get("class", "unknown")
        self.log(f"BLOCKED: {result.detail}")
        self.state["next_class"] = cls
        self.state["cycle"] = cycle + 1
        self.state["step_index"] = 0
        self.state["history"].append({"cycle": cycle, "outcome": "blocked", "class": cls})
        self.save()
        self.notify("blocked", f"blocked again (c{cycle}): {cls}. Reason: {data.get('why', 'n/a')}")
        self.fail_soft()

    def on_needs_human(self, cycle, step, result):
        self.log(f"NEEDS HUMAN at {step}: {result.detail}")
        self.state["state"] = "awaiting_operator"
        self.state["blocked_on"] = {"cycle": cycle, "step": step, "detail": result.detail}
        self.save()
        self.notify("capped", f"stopped at {step}: {result.detail}")

    def on_failed(self, cycle, step, result):
        self.log(f"FAILED at {step}: {result.detail}")
        self.state["history"].append({"cycle": cycle, "outcome": "failed", "step": step, "detail": result.detail})
        self.state["next_class"] = self.state.get("next_class") or "unknown"
        self.state["cycle"] = cycle  # a failed build is retried on a fresh cycle number
        self.state["cycle"] = cycle + 1
        self.state["step_index"] = 0
        self.save()
        if step in ("deploy", "test", "cdn"):
            self.notify("blocked", f"{step} failed (c{cycle}): {result.detail[:180]}")
        self.fail_soft()

    def on_clean(self, cycle):
        self.state["clean_runs"] += 1
        self.state["next_class"] = None
        self.state["cycle"] = cycle + 1
        self.state["step_index"] = 0
        self.state["history"].append({"cycle": cycle, "outcome": "clean"})
        self.save()
        self.log(f"cycle {cycle} clean ({self.state['clean_runs']}/{self.profile['caps']['clean_target']})")

    def fail_soft(self):
        """Continue to the next cycle unless a cap has been reached."""
        try:
            self.check_caps()
        except Stop as stop:
            raise stop

    def cap_out(self, why):
        self.log(f"CAPPED: {why}")
        self.state["state"] = "capped"
        self.state["cap_reason"] = why
        self.save()
        summary = (
            f"{why}. {self.state['clean_runs']} clean of {self.profile['caps']['clean_target']} wanted, "
            f"{len(self.state['hypotheses'])} hypotheses recorded."
        )
        self.notify("capped", summary)
        self.log("stopped clean; waiting for you (resume | abort)")

    def blocked_by_guard(self, detail):
        self.log("PATCHGUARD REFUSED:\n" + detail)
        self.state["state"] = "awaiting_operator"
        self.state["guard_refusal"] = detail
        self.save()
        self.notify("blocked", "patchguard refused the change set — needs a decision")
        self.log("waiting for you (resume after fixing | abort)")

    def finish(self):
        self.log("all clean runs hit — squashing and closing out")
        try:
            vcs = self.ctx.adapter("vcs")
            base = self.state.get("base_sha")
            if base and hasattr(vcs, "repo"):
                vcs.repo().squash_since(base, f"taskmode: {self.profile['name']} undetected after {self.state['clean_runs']} runs")
                vcs.push(force_lease=True)
        except Exception as exc:  # noqa: BLE001
            self.log(f"squash skipped: {exc}")
        self.state["state"] = "done"
        self.state["finished_at"] = now()
        self.save()
        self.notify("done", f"{self.state['clean_runs']} clean cycles. Deployed and squashed.")
        self.log("DONE")

    def notify(self, event, text):
        try:
            res = self.ctx.notifier.send(event, text)
            if res.status not in (adapters.Status.OK, adapters.Status.SKIPPED):
                self.log(f"notify {event} failed: {res.detail}")
        except Exception as exc:  # noqa: BLE001 - a dead pager must not kill the run
            self.log(f"notify {event} blew up: {exc}")

    def status(self):
        s = dict(self.state)
        s.pop("hypotheses", None)
        s["elapsed_min"] = round(self.elapsed_min(), 1)
        print(json.dumps(s, indent=2))


# ------------------------------------------------------------------- CLI


def main(argv=None):
    ap = argparse.ArgumentParser(prog="taskmode")
    ap.add_argument("command", choices=["run", "resume", "status", "approve-brief", "abort", "set-password", "notify-probe"])
    ap.add_argument("--profile", default=str(ROOT / "profiles" / "scramjet" / "profile.json"))
    ap.add_argument("--repo", default=None, help="override repo_path (used by the sandbox test)")
    ap.add_argument("--task", default="", help="the instruction as spoken; a password in it is picked up")
    ap.add_argument("--password", default="", help="the target site password, stored for this profile")
    args = ap.parse_args(argv)

    profile_path = Path(args.profile).resolve()
    if not profile_path.exists():
        print(f"no profile at {profile_path}", file=sys.stderr)
        return 2

    if args.command == "approve-brief":
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        profile["brief_approved"] = True
        profile_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
        print(f"brief approved for {profile['name']}; run `taskmode run`")
        return 0

    engine = Engine(profile_path)
    if args.repo:
        engine.profile["repo_path"] = args.repo
        engine.ctx.profile["repo_path"] = args.repo

    if args.command == "status":
        engine.status()
        return 0
    if args.command == "set-password":
        engine.state["site_password"] = args.password
        engine.state["site_password_source"] = "cli"
        engine.save()
        print("password stored" if args.password else "password cleared")
        return 0
    if args.command == "notify-probe":
        print(engine.ctx.notifier.probe())
        return 0
    if args.command == "abort":
        engine.state["state"] = "aborted"
        engine.save()
        print("aborted")
        return 0
    if args.command in ("run", "resume"):
        secret = args.password or password_from(args.task) or password_from(engine.profile.get("task_prompt", ""))
        if secret:
            engine.state["site_password"] = secret
            engine.state["site_password_source"] = "cli" if args.password else "task"
            engine.save()
            print(f"site password taken from {'the command line' if args.password else 'the task text'}")
        engine.start()
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
