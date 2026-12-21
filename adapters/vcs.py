"""git, via argv (never a shell string, so a space in a path cannot split a command).

The clean-tree gate exists because task mode commits every cycle: a dirty tree
plus `git add -A` swallows whatever the human was in the middle of editing.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from .base import Adapter, Result, Status, failed, ok, register, skipped

SYNTHETIC_BRANCH = "taskmode/auto"
IGNORE_LOCK = False


class Git:
    def __init__(self, root):
        self.root = Path(root)

    def run(self, *args, check=True, timeout=120):
        proc = subprocess.run(
            ["git", *args],
            cwd=str(self.root),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        if check and proc.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {(proc.stderr or proc.stdout).strip()[:500]}")
        return proc

    def is_repo(self) -> bool:
        return self.run("rev-parse", "--is-inside-work-tree", check=False).returncode == 0

    def dirty(self) -> list[str]:
        out = self.run("status", "--porcelain", check=False).stdout
        return [line for line in out.splitlines() if line.strip()]

    def changed(self) -> list[str]:
        """Paths changed in the working tree right now."""
        out = self.run("status", "--porcelain", check=False).stdout
        paths = []
        for line in out.splitlines():
            if not line.strip():
                continue
            body = line[3:]
            if " -> " in body:
                body = body.split(" -> ", 1)[1]
            paths.append(body.strip().strip('"'))
        return paths

    def current_branch(self) -> str:
        return self.run("rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()

    def head(self) -> str:
        return self.run("rev-parse", "HEAD", check=False).stdout.strip()

    def checkout_new(self, branch: str):
        # -B so a resumed run reuses the branch instead of dying on "already exists".
        self.run("checkout", "-B", branch)

    def add(self, paths):
        self.run("add", "--", *paths)

    def has_identity(self) -> bool:
        return bool(self.run("config", "user.email", check=False).stdout.strip())

    def use_identity(self, name: str, email: str):
        """Repo-local only, so a machine with no global git identity still commits."""
        self.run("config", "user.name", name)
        self.run("config", "user.email", email)

    def commit(self, message: str) -> str:
        self.run("commit", "-m", message, "--no-verify")
        return self.head()

    def push(self, remote="origin", branch=None, force_lease=False):
        args = ["push", "-u", remote, branch or self.current_branch()]
        if force_lease:
            args.insert(1, "--force-with-lease")
        self.run(*args, timeout=300)

    def reset_hard(self, rev="HEAD"):
        self.run("reset", "--hard", rev)

    def squash_since(self, base_rev: str, message: str):
        """Collapse everything after base_rev into one commit."""
        self.run("reset", "--soft", base_rev)
        self.run("commit", "-m", message, "--no-verify")


@register("vcs", "git")
class VcsGit(Adapter):
    needs_cursor = False

    def repo(self):
        return Git(self.cfg.get("path") or self.ctx.profile["repo_path"])

    def gate(self, allow=None) -> Result:
        g = self.repo()
        if not g.is_repo():
            return failed(f"not a git repo: {g.root}")
        # The engine writes its own stamp every cycle; that must not read as a stray edit.
        # `allow` holds the killed cycle's own declared paths, so a resume is not refused
        # by the very edits it made before dying.
        allow = {a.replace("\\", "/") for a in (allow or ())}
        dirty = [
            d for d in g.dirty()
            if ".deploy-stamp" not in d and d.split(": ", 1)[-1].strip().replace("\\", "/") not in allow
        ]
        if dirty:
            return failed(
                "tree is dirty before the cycle started:\n  "
                + "\n  ".join(dirty[:12])
                + "\n(stash or commit it, then resume -- `git add -A` would otherwise swallow it)"
            )
        return ok("tree clean")

    def start(self, cycle: int, allow=None) -> Result:
        gate = self.gate(allow)
        if not gate.ok:
            return gate
        g = self.repo()
        if not g.has_identity():
            g.use_identity(
                self.cfg.get("identity_name") or "jarvis taskmode",
                self.cfg.get("identity_email") or "taskmode@localhost",
            )
        base = g.head()
        branch = self.cfg.get("branch") or SYNTHETIC_BRANCH
        if branch != g.current_branch():
            g.checkout_new(branch)
        return ok("branch ready", branch=branch, base=base)

    def collect(self, declared) -> Result:
        """Stage exactly the declared paths, so an unlisted stray file stays unstaged."""
        g = self.repo()
        g.add(declared)
        staged = [
            line[3:].strip()
            for line in g.run("diff", "--cached", "--name-only").stdout.splitlines()
            if line.strip()
        ]
        return ok(f"{len(staged)} staged", staged=staged)

    def changed(self) -> list[str]:
        return self.repo().changed()

    def commit(self, message: str) -> Result:
        sha = self.repo().commit(message)
        return ok(f"committed {sha[:8]}", sha=sha)

    def push(self, force_lease: bool = False) -> Result:
        g = self.repo()
        branch = self.cfg.get("branch") or g.current_branch()
        has_remote = bool(g.run("remote", check=False).stdout.strip())
        if not has_remote:
            return skipped("no remote configured")
        try:
            g.push(branch=branch, force_lease=force_lease)
        except RuntimeError as exc:
            return failed(f"push failed: {str(exc)[:300]}")
        return ok(f"pushed {branch}", branch=branch)

    def syntax_gate(self, checks) -> Result:
        """Compile only what actually changed. A typo stops the cycle before the commit."""
        changed = self.repo().changed()
        ran, problems = [], []
        for check in checks or []:
            import fnmatch

            hits = [c for c in changed if fnmatch.fnmatch(c.replace("\\", "/"), check["glob"])]
            for hit in hits:
                proc = subprocess.run(
                    check["cmd"].replace("{file}", hit),
                    shell=True,
                    cwd=str(self.repo().root),
                    capture_output=True,
                    text=True,
                    timeout=120,
                    encoding="utf-8",
                    errors="replace",
                )
                ran.append(hit)
                if proc.returncode != 0:
                    problems.append(f"{hit}: {(proc.stderr or proc.stdout).strip()[:400]}")
        if problems:
            return failed("syntax gate failed:\n  " + "\n  ".join(problems))
        return ok(f"syntax ok ({len(ran)} file(s))")


@register("vcs", "noop")
class VcsNoop(Adapter):
    def gate(self):
        return skipped()

    def start(self, cycle):
        return skipped()

    def collect(self, declared):
        return skipped()

    def changed(self):
        return []

    def commit(self, message):
        return skipped()

    def syntax_gate(self, checks):
        return skipped()
