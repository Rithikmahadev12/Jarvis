"""Inference alone: print the pipeline, start nothing.

The first command on any repo the engine has not seen. It answers "what would
you do to this, and why" before a byte is patched.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import infer  # noqa: E402


def main(argv):
    repo = argv[1] if len(argv) > 1 else "."
    task = " ".join(argv[2:]) if len(argv) > 2 else ""
    if not Path(repo).is_dir():
        print(f"not a directory: {repo}")
        return 2

    result = infer.infer(repo, task)
    print(f"repo      {Path(repo).resolve()}")
    print(f"pipeline  {result['slug']}\n")
    for line in result["evidence"]:
        print(f"  {line}")
    if result["questions"]:
        print("\nit would ask:")
        for q in result["questions"]:
            print(f"  - {q}")
    print("\nprofile:")
    print(json.dumps(result["profile"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
