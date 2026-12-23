"""Shared pytest setup for the distill suites.

Puts the distill directory on ``sys.path`` once (its modules are imported by
bare name — the directory itself is not a valid package name), so individual
test modules do not each repeat the path bootstrap.
"""

from __future__ import annotations

import sys
from pathlib import Path

DISTILL_DIR = Path(__file__).resolve().parents[1]
if str(DISTILL_DIR) not in sys.path:
    sys.path.insert(0, str(DISTILL_DIR))
