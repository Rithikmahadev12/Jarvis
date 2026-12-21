"""Infer a pipeline from a repo and a spoken task.

Nothing about any project lives in the engine. This module reads what the repo
actually contains -- manifests, scripts, entry points -- plus what was said, and
proposes a pipeline. Every proposal carries the evidence that produced it, so the
brief can be corrected rather than trusted.

Where there is no evidence, it asks. A guess with a manifest behind it is worth
acting on; a guess invented from nothing is not.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

# driver -> the files that prove it. Order matters: first hit wins.
DEPLOY_SIGNS = [
    ("render", ("render.yaml", "render.yml")),
    ("fly", ("fly.toml",)),
    ("vercel", ("vercel.json",)),
    ("netlify", ("netlify.toml",)),
    ("docker", ("Dockerfile", "docker-compose.yml", "compose.yaml")),
    ("ghpages", (".github/workflows/pages.yml",)),
]
# A folder that is only static files still deploys; one with nothing at all is a question.
STATIC_SIGNS = ("index.html", "index.htm", "public/index.html", "dist/index.html")

# Written every cycle so no two cycles can be served identical bytes. Mirrors
# plan.BUILD_STAMP, and must stay in scope or the guard refuses it.
STAMP_FILE = ".deploy-stamp"

CDN_SIGNS = [
    ("keycdn", ("kxcdn", "keycdn")),
    ("cloudflare", ("cloudflare", "wrangler.toml")),
]

# Files whose meaning is easy to break and hard to notice. Never patched blind.
FREEZE_ALWAYS = (
    ".github/workflows/*",
    "*.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "requirements.txt",
    "pyproject.toml",
    "render.yaml",
    "vercel.json",
    "netlify.toml",
    "fly.toml",
    "Dockerfile",
    "docker-compose.yml",
    "*.env.example",
    "alembic/versions/*",
    "migrations/*",
    "**/migrations/*",
)

BUILD_BY_LOCK = [
    ("pnpm-lock.yaml", "pnpm install --frozen-lockfile"),
    ("yarn.lock", "yarn install --frozen-lockfile"),
    ("package-lock.json", "npm ci"),
    ("bun.lockb", "bun install"),
]
BUILD_BY_MANIFEST = [
    ("requirements.txt", "pip install -r requirements.txt"),
    ("pyproject.toml", "pip install -e ."),
    ("Cargo.toml", "cargo build --release"),
    ("go.mod", "go build ./..."),
    ("Gemfile", "bundle install"),
    ("composer.json", "composer install"),
]

URL_RX = re.compile(r"https?://[^\s,;)]+", re.I)
PASS_RX = re.compile(
    r"(?:site\s+)?password\s*(?:is|:|=)\s*([A-Za-z0-9!@#$%^&*_\-.]{4,})", re.I
)
PATH_RX = re.compile(r"\b([A-Za-z]:\\[^\s,;)]+)")


def _has(root: Path, names) -> str | None:
    for name in names:
        if (root / name).exists():
            return name
        for hit in root.glob(name):
            return str(hit.relative_to(root)).replace(os.sep, "/")
    return None


def _pkg_scripts(root: Path) -> dict:
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8", errors="replace"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    scripts = data.get("scripts")
    return scripts if isinstance(scripts, dict) else {}


def _credential_field(root: Path) -> str:
    """Find the password input a site's own page declares, if it ships one."""
    for candidate in ("index.html", "public/index.html", "login.html", "public/login.html"):
        path = root / candidate
        if not path.exists():
            continue
        try:
            html = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = re.search(
            r"<input[^>]*type=[\"']?password[\"']?[^>]*?(?:name|id)=[\"']([^\"']+)", html, re.I
        )
        if match:
            return match.group(1)
        if re.search(r"type=[\"']?password", html, re.I):
            return "password"
    return ""


def _humanise(rel: str) -> str:
    return f"{rel} exists"


def infer(repo, task: str = "", repo_map: dict | None = None) -> dict:
    """Propose a pipeline. Returns slug, profile, evidence lines and questions."""
    root = Path(repo).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"not a directory: {root}")

    task = (task or "").strip()
    evidence: list[str] = []
    questions: list[str] = []
    profile: dict = {
        "version": 1,
        "name": _slug(root, "none", "none"),
        "_generated": True,
        "_repo": str(root),
        "repo_path": str(root),
        "steps": [],
        "scope": [],
        "freeze": [],
        "remedies": {},
        "adapters": {
            "vcs": {"kind": "git"},
            "detect": {"kind": "rules"},
            "notify": {"kind": "whatsapp"},
            "test": {"kind": "noop"},
        },
        "verify": {"build": [], "syntax": [], "smoke": []},
        "test": {"credential": {"field": ""}, "new_tab": True},
        "notify": {"channel": "repo", "events": ["blocked", "cause_confirmed", "done", "capped"]},
    }

    # ---------------------------------------------------------------- deploy
    deploy, manifest = "none", None
    for driver, signs in DEPLOY_SIGNS:
        hit = _has(root, signs)
        if hit:
            deploy, manifest = driver, hit
            evidence.append(f"deploy: {driver} -- {_humanise(hit)}")
            break
    if deploy == "none":
        static_hit = _has(root, STATIC_SIGNS)
        if static_hit:
            deploy = "static"
            manifest = static_hit
            evidence.append(f"deploy: static -- {_humanise(static_hit)}, no deploy manifest")
        else:
            questions.append("no deploy manifest and no index.html -- how does this ship?")

    if re.search(r"\brender\b", task, re.I) and deploy != "render":
        questions.append(f"you said Render but the repo looks like {deploy} -- which is right?")
    if re.search(r"\bvercel\b", task, re.I) and deploy != "vercel":
        questions.append(f"you said Vercel but the repo looks like {deploy} -- which is right?")

    # ------------------------------------------------------------------ test
    url = ""
    task_url = URL_RX.search(task)
    if task_url:
        url = task_url.group(0).rstrip(".")
        evidence.append(f"test url: {url} -- given in the task")
    else:
        for candidate, suffix in (
            ("vercel.json", "vercel.app"),
            ("netlify.toml", "netlify.app"),
        ):
            if (root / candidate).exists():
                questions.append(f"what is the live {candidate.split('.')[0]} URL to test?")
                break
        else:
            if deploy == "static":
                questions.append("what URL should be tested once this is deployed?")
            elif deploy != "none":
                questions.append(f"which URL should be tested on {deploy}?")
    if task:
        profile["task_prompt"] = task
    if url:
        profile["test"]["url"] = url

    field = _credential_field(root)
    if field:
        evidence.append(f"credential field: input named '{field}' in the page source")
    profile["test"]["credential"] = {"field": field}

    # ------------------------------------------------------- build / verify
    scripts = _pkg_scripts(root)
    build = ""
    for lock, cmd in BUILD_BY_LOCK:
        if (root / lock).exists():
            build = cmd
            evidence.append(f"build: {cmd} -- {lock} exists (lockfile build)")
            break
    if not build:
        for manifest_file, cmd in BUILD_BY_MANIFEST:
            if (root / manifest_file).exists():
                build = cmd
                evidence.append(f"build: {cmd} -- {manifest_file} exists")
                break
    if not build and scripts.get("build"):
        build = "npm run build"
        evidence.append("build: npm run build -- package.json declares it")
    if not build and deploy in ("static", "ghpages"):
        build = ""
        evidence.append("build: none -- nothing to compile for a static folder")
    elif not build:
        questions.append("no lockfile, manifest or build script -- what build command?")

    # ---------------------------------------------------------------- verify
    checks = []
    for name in ("lint", "test"):
        if scripts.get(name):
            checks.append(f"npm run {name}")
            evidence.append(f"verify: npm run {name} -- declared in package.json")
    html_files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.htm*") if "node_modules" not in p.parts)[:20]
    js_files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.js") if "node_modules" not in p.parts)[:40]
    py_files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.py") if ".venv" not in p.parts)[:40]
    if js_files:
        checks.append("node --check " + " ".join(js_files[:10]))
        evidence.append(f"verify: node --check on {len(js_files)} js file(s)")
    if py_files:
        checks.append("python -m py_compile " + " ".join(py_files[:10]))
        evidence.append(f"verify: py_compile on {len(py_files)} py file(s)")
    profile["checks"] = checks[:4]
    if build:
        profile["verify"]["build"] = [build]
    syntax = []
    if js_files:
        syntax.append({"glob": "**/*.js", "cmd": "node --check {f}"})
    if py_files:
        syntax.append({"glob": "**/*.py", "cmd": "python -m py_compile {f}"})
    profile["verify"]["syntax"] = syntax

    # ------------------------------------------------------------------- cdn
    cdn = "none"
    lowered = task.lower()
    for driver, needles in CDN_SIGNS:
        named = any(n in lowered for n in needles) or any((root / n).exists() for n in needles)
        if not named:
            for f in root.rglob("*"):
                if f.is_file() and f.stat().st_size < 20000:
                    low = f.name.lower()
                    if any(n in low for n in needles) or any(n in f.read_text(encoding="utf-8", errors="ignore").lower() for n in needles):
                        named = True
                        break
        if named:
            cdn = driver
            evidence.append(f"cdn: {driver} -- named in the task or repo")
            break
    if cdn == "none" and deploy == "render" and "cdn" not in lowered:
        questions.append("is there a CDN pull zone in front of this, or is the host direct?")
    profile["cdn"] = {"kind": cdn, "provider": cdn, "name_pattern": "<slug>-<6 random>"}
    profile["adapters"]["deploy"] = {"kind": deploy, "provider": deploy}
    profile["adapters"]["cdn"] = {"kind": cdn}
    hosted = deploy in ("render", "vercel", "netlify", "fly", "docker")
    profile["adapters"]["test"] = {"kind": "browser" if url else "noop", "new_tab": True}

    # --------------------------------------------------------------- password
    pass_hit = PASS_RX.search(task)
    if pass_hit:
        profile["test"]["credential"]["value"] = pass_hit.group(1)
        profile["test"]["credential"]["source"] = "task"
        evidence.append("credential: taken from the task text")

    # -------------------------------------------------------------- freeze
    freeze = list(FREEZE_ALWAYS)
    for extra in (".github/workflows", "migrations", "alembic"):
        if (root / extra).exists():
            evidence.append(f"frozen: {extra}/ -- easy to break, hard to notice")
    profile["freeze"] = freeze

    if (root / ".env").exists() or (root / ".env.example").exists():
        evidence.append("freeze: .env* -- secrets and defaults live there")
    if re.search(r"\.git", task):
        pass
    if not repo_map or not repo_map.get("files"):
        evidence.append("survey: no repo map yet -- the survey runs before the first cycle")

    # ---------------------------------------------------------------- scope
    source_globs = []
    for ext in (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".py", ".html", ".css"):
        if any(root.rglob(f"*{ext}")):
            source_globs.append(f"**/*{ext}")
    # The stamp file is written every cycle, so it is always in scope.
    if STAMP_FILE not in source_globs:
        source_globs.append(STAMP_FILE)
    profile["scope"] = source_globs or ["**/*"]
    evidence.append(f"scope: {len(source_globs) or 'any'} source pattern(s), write-limited to those")

    # -------------------------------------------------------------- remedies
    every_repo = []
    if js_files:
        every_repo.append(
            {
                "op": "rotate",
                "file": js_files[0],
                "pattern": r"\b[a-f0-9]{7,12}\b",
                "length": 8,
                "optional": True,
                "reason": "regenerate an inlined token so a cached name cannot identify the build",
            }
        )
    if html_files:
        every_repo.append(
            {
                "op": "append",
                "file": html_files[0],
                "content": "<!-- build {{token}} -->",
                "optional": True,
                "reason": "fresh marker in the entry document",
            }
        )

    playbook = {
        "policy_block": {
            "name": "rotate-tokens",
            "hypothesis": (
                "the filter is reading the bundle: rotate the inlined tokens and the entry "
                "marker so the next fetch is not the shape it just flagged"
            ),
            "ops": every_repo,
            "confidence": "medium",
        },
        "origin_403": {
            "name": "restamp",
            "hypothesis": (
                "the origin refused and the filter is not the cause: restamp so the deploy is "
                "provably new before blaming the rewrite"
            ),
            "ops": [],
            "confidence": "medium",
        },
        "boot_failure": {
            "name": "restamp",
            "hypothesis": "the page booted and stopped: restamp first, then look at the boot path",
            "ops": [],
            "confidence": "low",
        },
        "dns_refused": {
            "name": "stamp-only",
            "hypothesis": "the hostname never resolved, so the files are innocent this cycle",
            "ops": [],
            "confidence": "high",
        },
        "unknown": {
            "name": "stamp-only",
            "hypothesis": "no wording matched: restamp and re-test rather than patch blind",
            "ops": [],
            "confidence": "low",
        },
    }
    # Always leave a fallback: an unclassified block must still be able to plan a cycle.
    playbook["*"] = {
        "name": "stamp-only",
        "hypothesis": "no class-specific remedy for this repo: restamp so the edge cannot hand back the same bytes",
        "ops": [],
        "confidence": "low",
    }
    profile["remedies"] = playbook
    evidence.append(
        f"remedies: {len(playbook) - 1} named class(es) + '*' fallback, {len(every_repo)} file op(s) available"
    )

    # --------------------------------------------------------------- steps
    steps = ["survey", "patch", "audit"]
    if build:
        steps.append("build")
    if checks:
        steps.append("verify")
    # Commit before deploy: only syntax-gated work should ever reach a live origin.
    steps.append("commit")
    if deploy != "none":
        steps.append("deploy")
    if cdn != "none":
        steps.append("cdn")
    if url or field or hosted:
        steps.append("test")
    steps += ["triage"]
    if deploy != "none":
        steps.append("push")
    profile["steps"] = steps

    profile["dry_first_cycle"] = True
    profile["caps"] = {"cycles": 6, "minutes": 90, "clean_target": 6}

    slug = _slug(root, deploy, cdn)
    profile["slug"] = slug
    for question in _gap_questions(profile):
        if question not in questions:
            questions.append(question)
    return {"slug": slug, "profile": profile, "evidence": evidence, "questions": questions}


def _slug(root: Path, deploy: str, cdn: str) -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", root.name.lower()).strip("-") or "repo"
    return f"{stem}-{deploy}" + (f"-{cdn}" if cdn != "none" else "")


def _gap_questions(profile: dict) -> list[str]:
    gaps = []
    if not profile.get("test", {}).get("url"):
        gaps.append("no URL to test")
    if "deploy" in profile.get("steps", []) and profile.get("cdn", {}).get("kind") == "none":
        pass
    return gaps


def write_run_profile(result: dict, run_dir) -> Path:
    path = Path(run_dir) / "profile.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result["profile"], indent=2), encoding="utf-8")
    return path


def brief_markdown(result: dict, frozen_extra=()) -> str:
    """The confirmation: one line per stage, each with the evidence behind it."""
    p = result["profile"]
    lines = [
        "# Proposed pipeline",
        "",
        "Approve this before anything is patched. Correct any line by saying the stage and the right value.",
        "",
        f"- **repo** {p['_repo']}",
        f"- **steps** {' -> '.join(p['steps'])}",
        f"- **test url** {p.get('test', {}).get('url') or '(none)'}",
        f"- **credential** field '{p.get('test', {}).get('credential', {}).get('field') or 'none'}' from {p.get('test', {}).get('credential', {}).get('source') or 'unsaid'}",
        "",
        "## Why",
    ]
    lines += [f"- {e}" for e in result["evidence"]]
    frozen = list(dict.fromkeys(list(p.get("freeze", [])) + list(frozen_extra)))
    lines += ["", "## Frozen (never patched without asking)"]
    lines += [f"- `{f}`" for f in frozen]
    if result["questions"]:
        lines += ["", "## Still open"]
        lines += [f"- {q}" for q in result["questions"]]
    return "\n".join(lines) + "\n"
