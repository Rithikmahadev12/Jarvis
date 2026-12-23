#!/usr/bin/env python3
"""patch-skydive-inferway.py - make Inferway the Skydive screen-control brain.

Anchored, idempotent edits to the jarvis_cat tree:
  vendor/freefall/providers/__init__.py  add the "inferway" vendor alias
  vendor/freefall/config.py              key env + base URL for inferway
  pilot.py                              KEY_NAMES, DEFAULT_PROVIDER, fallback retry
  config.py                             hands defaults: inferway + gemini fallback

Usage:
  python patch-skydive-inferway.py --check [--root DIR]
  python patch-skydive-inferway.py --write [--root DIR]

--check writes nothing. --write keeps a .bak of the original (never overwritten)
and py_compile's each edited file in a temp copy before writing it; a file that
fails to compile is left untouched.
"""
from __future__ import annotations

import argparse
import py_compile
import re
import shutil
import sys
import tempfile
from pathlib import Path

INFERWAY = "inferway:qwen/qwen4-35b-a3b-uncensored"
GEMINI = "gemini:gemini-3.1-flash-lite"

RULES = []


def R(file, name, anchor, replacement, marker):
    RULES.append(dict(file=file, name=name, anchor=anchor, replacement=replacement, marker=marker))


R("vendor/freefall/providers/__init__.py",
  "add the inferway vendor alias",
  '    "openai-compatible": "openai_compatible",\n',
  '    "inferway": "openai_compatible",\n    "openai-compatible": "openai_compatible",\n',
  '"inferway": "openai_compatible"')

R("vendor/freefall/config.py",
  "inferway key env",
  '    "openrouter": ["OPENROUTER_API_KEY"],\n',
  '    "openrouter": ["OPENROUTER_API_KEY"],\n    "inferway": ["INFERWAY_API_KEY"],\n',
  '"inferway": ["INFERWAY_API_KEY"]')

R("vendor/freefall/config.py",
  "inferway base URL",
  '    "openrouter": "https://openrouter.ai/api/v1",\n',
  '    "openrouter": "https://openrouter.ai/api/v1",\n    "inferway": "https://api.inferway.ai/v1",\n',
  '"inferway": "https://api.inferway.ai/v1"')

R("pilot.py", "KEY_NAMES inferway entry",
  '"openrouter": "OPENROUTER_API_KEY", "deepseek": "DEEPSEEK_API_KEY"}',
  '"openrouter": "OPENROUTER_API_KEY", "deepseek": "DEEPSEEK_API_KEY",\n             "inferway": "INFERWAY_API_KEY"}',
  '"inferway": "INFERWAY_API_KEY"')

R("pilot.py", "default provider -> inferway, gemini fallback constant",
  'DEFAULT_PROVIDER = "gemini:gemini-3.1-flash-lite"\n',
  'DEFAULT_PROVIDER = "inferway:qwen/qwen4-35b-a3b-uncensored"\nDEFAULT_FALLBACK = "gemini:gemini-3.1-flash-lite"\n',
  'DEFAULT_PROVIDER = "inferway:')

R("pilot.py", "provider_specs helper",
  'FALLBACK = "\\x00fallback:"\nREFUSED = "\\x00refused:"\n',
  'FALLBACK = "\\x00fallback:"\nREFUSED = "\\x00refused:"\n\n\n'
  'def provider_specs(cfg: dict) -> list:\n'
  '    """Specs to try, in order: the one chosen, then the fallback once."""\n'
  '    primary = str((cfg or {}).get("provider") or DEFAULT_PROVIDER)\n'
  '    fallback = str((cfg or {}).get("fallback_provider") or DEFAULT_FALLBACK)\n'
  '    return [primary] if not fallback or fallback == primary else [primary, fallback]\n',
  'def provider_specs(cfg: dict)')

R("pilot.py", "problem(): passes when either key is set",
  '    def problem(self) -> str:\n'
  '        """Why it cannot run, or \'\' when it can."""\n'
  '        load_env()\n'
  '        if sys.version_info < (3, 11):\n'
  '            return "Screen control needs Python 3.11 or newer."\n'
  '        vendor = str(self.cfg.get("provider") or DEFAULT_PROVIDER).split(":")[0]\n'
  '        name = KEY_NAMES.get(vendor)\n'
  '        if name and self.cfg.get("api_key"):\n'
  '            os.environ[name] = self.cfg["api_key"]\n'
  '        if name and not os.environ.get(name):\n'
  '            return f"I need an API key. Put {name} in your Jarvis .env file."\n'
  '        return ""\n',
  '    def problem(self) -> str:\n'
  '        """Why it cannot run, or \'\' when it can."""\n'
  '        load_env()\n'
  '        if sys.version_info < (3, 11):\n'
  '            return "Screen control needs Python 3.11 or newer."\n'
  '        primary = str(self.cfg.get("provider") or DEFAULT_PROVIDER)\n'
  '        missing = []\n'
  '        for spec in provider_specs(self.cfg):\n'
  '            vendor = spec.split(":")[0]\n'
  '            name = KEY_NAMES.get(vendor)\n'
  '            if name and self.cfg.get("api_key") and spec == primary:\n'
  '                os.environ[name] = self.cfg["api_key"]\n'
  '            if not name or os.environ.get(name):\n'
  '                return ""\n'
  '            missing.append(name)\n'
  '        return f"I need an API key. Put {missing[0]} in your Jarvis .env file."\n',
  'for spec in provider_specs(self.cfg):')

R("pilot.py", "_thread(): retry once on the fallback provider",
  '    def _thread(self, task: str, guide: bool) -> None:\n'
  '        try:\n'
  '            summary = asyncio.run(self._run(task, guide))\n'
  '        except Exception as exc:\n'
  '            summary = f"That failed: {type(exc).__name__}: {exc}"\n'
  '            stopped = bool(self._killswitch and self._killswitch.stopped)\n'
  '            if can_fall_back(summary, 0, stopped):\n'
  '                self._killswitch, self.busy = None, False\n'
  '                self.fallback.emit(task, summary)\n'
  '                return\n'
  '        self._killswitch, self.busy = None, False\n',
  '    def _thread(self, task: str, guide: bool) -> None:\n'
  '        specs = provider_specs(self.cfg)\n'
  '        summary = ""\n'
  '        for i, spec in enumerate(specs):\n'
  '            try:\n'
  '                summary = asyncio.run(self._run(task, guide, spec))\n'
  '            except Exception as exc:\n'
  '                summary = f"That failed: {type(exc).__name__}: {exc}"\n'
  '                if not (self._killswitch and self._killswitch.stopped):\n'
  '                    summary = FALLBACK + summary\n'
  '            stopped = bool(self._killswitch and self._killswitch.stopped)\n'
  '            if not (summary.startswith(FALLBACK) and can_fall_back(summary, 0, stopped) and i + 1 < len(specs)):\n'
  '                break\n'
  '            self._killswitch, self.busy = None, False\n'
  '            print(f"  hands   : {spec} did nothing - retrying with {specs[i + 1]}")\n'
  '        self._killswitch, self.busy = None, False\n',
  'specs = provider_specs(self.cfg)')

R("pilot.py", "_run() takes a provider spec",
  '    async def _run(self, task: str, guide: bool) -> str:\n',
  '    async def _run(self, task: str, guide: bool, spec: Optional[str] = None) -> str:\n',
  'async def _run(self, task: str, guide: bool, spec')

R("pilot.py", "_run() uses the spec it was given",
  '        provider_spec = str(self.cfg.get("provider") or DEFAULT_PROVIDER)\n'
  '        provider = get_provider(provider_spec, cfg)\n',
  '        provider_spec = str(spec or self.cfg.get("provider") or DEFAULT_PROVIDER)\n'
  '        provider = get_provider(provider_spec, cfg)\n',
  'provider_spec = str(spec or self.cfg.get("provider") or DEFAULT_PROVIDER)')

CONFIG_FILE = "config.py"


def patch_config_hands(text: str):
    """Set the hands defaults: Inferway primary, Gemini flash-lite fallback."""
    if '"fallback_provider"' in text:
        return text, [("ALREADY", "hands defaults", "")]
    m = re.search(r'"hands"\s*:\s*\{([^{}]*)\}', text)
    if not m:
        return text, [("MISSING", "hands defaults", 'no "hands": {...} literal')]
    inner = m.group(1)

    def swap(mm):
        ws = mm.group(1)
        return (ws + '"provider": "' + INFERWAY + '",'
                + ws + '"fallback_provider": "' + GEMINI + '"')

    if '"provider"' in inner:
        inner, n = re.subn(r'(\r?\n[ \t]*)("provider"\s*:\s*)"[^"]*"', swap, inner, count=1)
        if n != 1:
            return text, [("MISSING", "hands defaults", "provider line not replaced")]
    else:
        inner = '\n        "provider": "' + INFERWAY + '",\n        "fallback_provider": "' + GEMINI + '",' + inner
    new = text[:m.start()] + '"hands": {' + inner + '}' + text[m.end():]
    return new, [("MATCH", "hands defaults", "")]


def compile_ok(text: str, name: str) -> bool:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
        fh.write(text)
        tmp = fh.name
    try:
        py_compile.compile(tmp, cfile=tmp + "c", doraise=True)
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"  COMPILE FAILED for {name}: {exc}")
        return False
    finally:
        for p in (tmp, tmp + "c"):
            try:
                Path(p).unlink()
            except OSError:
                pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".", help="the jarvis_cat folder")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--write", action="store_true")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    if not (root / "pilot.py").exists():
        print(f"pilot.py not found in {root}")
        return 2

    files = sorted({r["file"] for r in RULES} | {CONFIG_FILE})
    print()
    for rel in files:
        path = root / rel
        if not path.exists():
            print(f"{rel}: MISSING FILE")
            continue
        text = path.read_text(encoding="utf-8")
        original = text
        print(f"{rel}  ({len(text.encode('utf-8'))} bytes)")
        if rel == CONFIG_FILE:
            text, results = patch_config_hands(text)
        else:
            results = []
            for r in [x for x in RULES if x["file"] == rel]:
                if r["marker"] in text:
                    results.append(("ALREADY", r["name"], ""))
                    continue
                n = text.count(r["anchor"])
                if n != 1:
                    results.append(("MISSING", r["name"], f"anchor found {n} times"))
                    continue
                text = text.replace(r["anchor"], r["replacement"], 1)
                results.append(("MATCH", r["name"], ""))
        for state, name, why in results:
            print(f"  {state:<8} {name}" + (f"  ({why})" if why else ""))
        if text != original:
            if args.write:
                if compile_ok(text, rel):
                    bak = path.with_name(path.name + ".bak")
                    if not bak.exists():
                        shutil.copy2(path, bak)
                    path.write_text(text, encoding="utf-8")
                else:
                    print(f"  not written: {rel} did not compile")
    print()
    print("written - backups are *.bak beside each file" if args.write
          else "nothing written - rerun with --write to apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())

