"""camfx — camera effects for Jarvis.

An effect is a folder of plain files: an effect.yaml (JSON is valid YAML, so the
spec parses with the standard library) plus whatever art and sounds it uses.
Nothing in an effect is Python, so you or Claude can retune one by editing text.

Pipeline: camera -> person mask -> composited layers -> virtual camera -> Teams.
"""

from __future__ import annotations

__version__ = "1.0"

EFFECTS_DIR_NAME = "effects"
