# Jarvis task mode

Point it at a repo and a task in plain words. It surveys the repo, infers a
pipeline, shows you what it inferred, and only then starts working — patch,
verify, deploy, test, triage, repeat.

Nothing about any particular project lives in the engine. Deploy hosts, CDNs,
test signals and credentials are all inferred from the repo or told to you, and
every one of those guesses is shown with the file that produced it before a
single byte changes.

## Preview first

    python tools\preview.py --repo C:\path\to\repo --task "what you want done"

Prints the pipeline it would run, one line per stage with its evidence, and the
questions it could not answer. Starts nothing.

## Run

    python taskmode.py --repo C:\path\to\repo --task "make X stop being blocked"

It surveys, writes `.jarvis/brief.md`, and stops. Read the brief — every stage is
listed with the reason it was chosen. Wrong guess? Correct it in the run profile
under `.jarvis/run/<slug>/profile.json`. Then:

    python taskmode.py approve-brief
    python taskmode.py --repo C:\path\to\repo run

The first cycle never pushes, so you can read the diff.

## What it infers, and from what

| Stage | Evidence it looks for |
|---|---|
| build | lockfile, manifest, `build` script |
| deploy | `render.yaml`, `fly.toml`, `vercel.json`, `netlify.toml`, `Dockerfile`, a bare static folder |
| cdn | `keycdn`/`kxcdn`/`cloudflare` by file name or contents |
| test | a URL in the task, or the deploy config's own hostname |
| credential | a password input in the page source, then the task text, then the per-host store |

No manifest at all means a question, not a guess.

## Credentials

    python tools\credstore.py set https://example.com --field pw --value ...

Stored per host in `.jarvis/credentials.json`, plaintext, and never printed in
the log. Task text beats the store; `--password` beats both for one run.

## Limits

Six cycles or ninety minutes, whichever comes first, then it stops, saves state
and pings you. A blocked run saves a triage bundle (page text, screenshot, the
real request status) and classifies it — DNS refused, policy block page, or a
genuine 403 from the origin — because those are three different fixes.

## Taking the machine back

Move the mouse or type and it suspends silently, draws nothing, stops clicking.
Sixty idle seconds and it resumes on its own. The tray toggle or "hold" forces
it; "keep going" resumes at once. Never exclusive fullscreen — windowed or
borderless only, or captures come back black.

## Files

`taskmode.py` engine · `infer.py` inference · `tools/patchguard.py` scope and
freeze fence · `adapters/` one driver each · `profiles/_schema.json` the profile
contract · `hold.py`, `overlay.py`, `pilot_uia.py` input and drawing.

Every cycle must cite the files it touches. Frozen paths, unlisted files and
lockfile-only churn are refused, and a cycle that changes nothing is treated as
convergence — it passes only if the test still comes back clean.

Worked example: an anti-filter proxy on Render behind a KeyCDN pull zone. Its
run profile is one JSON file, generated on first run; nothing about it is
compiled in.

## Where keys go

All API keys (INFERWAY_API_KEY, GEMINI_API_KEY, GROQ_API_KEY, E2B_API_KEY, ...) go in the repo-root `.env`, which is gitignored. `~/.jarvis-cat/.env` is read only when a frozen exe is started with no repo root beside it. The streaming hands brain (gemini-live) is opt-in: set `provider` under `hands` to `gemini-live`, and `live_model` if you want a model other than gemini-4-live.

### Server address

`JARVIS_URL` is baked into the exe at build time so a fresh install asks nobody anything. Locally it is read from the repo-root `.env`. CI has no `.env` — that is the point of gitignoring it — so the workflow reads the repository *variable* `vars.JARVIS_URL` instead. Set it once under Settings → Secrets and variables → Actions → Variables; a secret will not work, `vars.` only reads variables. Unset, the build warns and ships an exe that asks on first run.

At run time the address resolves in this order: the process environment, the repo-root `.env`, `%LOCALAPPDATA%\JarvisApp\.env`, `launcher.json`, the last address that answered, then any `url_fallbacks`, and finally the dialog. Every candidate except the dialog is health-checked against `/health`, so a blocked host is skipped and the one that answers is remembered instead of the exe booting into a dead address.

## Built with

Jarvis's notch is the island from [OpenPixel](https://github.com/JustNightt/OpenPixel) by justnightt, used under its Source-Available Personal Use & Mandatory Attribution licence. Its source is vendored unmodified in `third_party/openpixel/` with its licence; see `docs/OPENPIXEL-NOTCH.md`.
