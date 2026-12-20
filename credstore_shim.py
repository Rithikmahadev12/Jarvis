"""credstore, rooted at the Jarvis tree rather than the shell's cwd."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tools import credstore as _c  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))


def remember(root, url, field, value, note=""):
    return _c.remember(root or ROOT, url, field, value, note)


def resolve(profile, cli_value, task_value, root, url):
    return _c.resolve(profile, cli_value, task_value, root or ROOT, url)


def lookup(root, url):
    return _c.lookup(root or ROOT, url)
