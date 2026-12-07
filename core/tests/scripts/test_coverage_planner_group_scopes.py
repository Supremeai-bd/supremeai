"""Real-repo GROUPS scope resolution for the coverage planner (issue #471).

বাংলা: ``scripts/ci/plan_backend_test_groups.py`` এই checkout-এ নেই (CI-plane
আর্টিফ্যাক্ট) — এই suite-টি ``core/tests/conftest.py``-এর collection-gate দ্বারা
গেট করা: planner থাকলে স্বাভাবিকভাবেই collect+run হয়, না থাকলে collect-ই হয় না
(সৎ অনুপস্থিতি — নতুন skip-marker constitution test_guard-ব্লকড)।

The real GROUPS paths resolve to non-empty scopes on the live tree —
a typo'd group path would silently produce an empty scope hash.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
CKEY_PATH = REPO_ROOT / "scripts" / "ci" / "coverage_cache_keys.py"

_spec = importlib.util.spec_from_file_location("coverage_cache_keys", CKEY_PATH)
ckey = importlib.util.module_from_spec(_spec)
sys.modules["coverage_cache_keys"] = ckey
_spec.loader.exec_module(ckey)


def test_real_repo_group_scopes_resolve(tmp_path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))
    import plan_backend_test_groups as planner  # noqa: PLC0415

    for key, (_, paths) in planner.GROUPS.items():
        scope = ckey.resolve_group_scope(REPO_ROOT / "backend", paths)
        assert scope, f"group {key} resolved to an empty scope"
