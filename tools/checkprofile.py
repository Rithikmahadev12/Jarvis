# Check a task-mode profile without running it.
#   python tools\checkprofile.py profiles\myproject\profile.json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import schema_lite  # noqa: E402

SCHEMA = Path(__file__).resolve().parent.parent / "profiles" / "_schema.json"


def main(path: str) -> int:
    try:
        profile = schema_lite.load_profile(path, str(SCHEMA))
    except schema_lite.SchemaError as exc:
        print(f"REFUSED {path}")
        for err in exc.errors:
            print(f"  - {err}")
        return 1
    print(f"OK {profile['name']} v{profile['version']}: {len(profile['steps'])} steps, "
          f"{len(profile['scope'])} scope globs, {len(profile['freeze'])} frozen")
    print(f"   caps: {profile['caps']['cycles']} cycles / {profile['caps']['minutes']} min / "
          f"{profile['caps']['clean_target']} clean wanted")
    cred = ((profile["adapters"].get("test") or {}).get("credential")) or {}
    if cred:
        print(f"   password: {len(cred.get('value') or '')} chars in the profile, or spoken with the task")
    if (profile.get("notify") or {}).get("channel", "repo") in ("repo", "auto"):
        print("   notify: repo channel — run `taskmode notify-probe` before the first run")
    for stage, cfg in profile["adapters"].items():
        if cfg.get("kind") == "noop":
            print(f"   note: {stage} is a noop")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else str(SCHEMA.parent / "scramjet" / "profile.json")))
