# profiles/ — binding a new project

Task mode ships with no knowledge of any project. A profile is the whole binding:
about a dozen fields, hand-written once. The engine does not change when you add one.

## Add one

```powershell
New-Item -ItemType Directory C:\Users\Rithik\Jarvis\profiles\myproject
Copy-Item C:\Users\Rithik\Jarvis\profiles\sandbox-static\profile.json C:\Users\Rithik\Jarvis\profiles\myproject\profile.json
notepad C:\Users\Rithik\Jarvis\profiles\myproject\profile.json
python C:\Users\Rithik\Jarvis\tools\checkprofile.py C:\Users\Rithik\Jarvis\profiles\myproject\profile.json
```

`checkprofile.py` validates against `_schema.json` and names the bad field. A
profile that fails validation is refused at load, before anything runs.

## The fields that decide whether a run is safe

| field | what it does | get it wrong and… |
| --- | --- | --- |
| `scope` | globs the cycle is allowed to touch | it patches the README, the lockfile, whatever |
| `freeze` | globs it may never touch | a migration or a CI workflow gets walked over |
| `steps` | the pipeline, in order | a stage runs before the thing it depends on |
| `caps` | cycles, wall clock, clean runs wanted | it grinds all night on a dead theory |
| `remedies` | per-class playbook: what to change, and the hypothesis | it stamps the same file six times |

Scope is an allow-list, and patchguard refuses anything a plan did not cite. If
in doubt, make `scope` narrow and `freeze` wide; a refusal costs one `resume`, a
walked-over migration costs a day.

## The playbook

`remedies` is keyed by triage class — `policy_block`, `origin_403`, `dns_refused`,
`boot_failure`, `unknown`, plus `*` as the last resort. Each entry needs:

- `name` — short, appears in the log and in the hypothesis history
- `hypothesis` — the sentence a human reads at 2am
- `ops` — `replace`, `regex`, `rotate`, `append`, `write`; `rotate` regenerates a
  token in place and mirrors it into the files that reference it

A class with no entry and no `*` stops the run with `cannot plan cycle N`.

## First run

`brief_approved` starts `false`. The first run surveys, writes `brief.md`, and
stops before the first patch. Read it, add anything it flagged to `freeze`, then:

```powershell
python C:\Users\Rithik\Jarvis\taskmode.py approve-brief --profile C:\Users\Rithik\Jarvis\profiles\myproject\profile.json
python C:\Users\Rithik\Jarvis\taskmode.py run --profile C:\Users\Rithik\Jarvis\profiles\myproject\profile.json
```

`dry_first_cycle: true` makes cycle 1 commit without pushing, so you can read the
ordering before anything reaches the live origin.

## Stages you do not have

Bind the adapter to `{"kind": "noop"}` and drop the step. `sandbox-static` does
exactly that: no deploy, no CDN, no credential, one clean cycle.

## Where it writes

`%USERPROFILE%\.jarvis\state\<name>.json` (resumable, one per profile) and
`%USERPROFILE%\.jarvis\runs\<name>\` (log, plans, triage bundles, screenshots).
Nothing is written into the target repo except the patch itself.
