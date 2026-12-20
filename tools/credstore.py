"""Per-host credentials, told once.

The password belongs to the *site being tested*, not to this tool and not to an
env var. Say it once against a host and every later task on that host finds it.

Plaintext on disk by design: it has to be readable by a run that started before
the password was spoken. Keep the store out of git.
"""

from __future__ import annotations

import json
import os

STORE = os.path.join(".jarvis", "credentials.json")


def _path(root="."):
    return os.path.join(root, STORE)


def load(root=".") -> dict:
    try:
        with open(_path(root), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def host_of(url: str) -> str:
    host = (url or "").split("://", 1)[-1].split("/", 1)[0]
    return host.split(":", 1)[0].lower().removeprefix("www.")


def remember(root, url, field, value, note=""):
    """Write one host entry. Empty value clears it."""
    store = load(root)
    host = host_of(url)
    if not host:
        return None
    if value:
        store[host] = {"field": field or "", "value": value, "note": note}
    else:
        store.pop(host, None)
    path = _path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(store, fh, indent=2, sort_keys=True)
    return host


def lookup(root, url) -> dict | None:
    return load(root).get(host_of(url))


def resolve(profile, cli_value, task_value, root, url) -> tuple[str, str, str]:
    """Return (value, field, source). Precedence is task > CLI > store > profile."""
    test = (profile or {}).get("test") or {}
    cred = test.get("credential") or {}
    field = cred.get("field") or ""

    if task_value:
        return task_value, field, "task"
    if cli_value:
        return cli_value, field, "cli"
    hit = lookup(root, url or test.get("url") or "")
    if hit and hit.get("value"):
        return hit["value"], hit.get("field") or field, "store"
    if cred.get("value"):
        return cred["value"], field, "profile"
    return "", field, "none"
