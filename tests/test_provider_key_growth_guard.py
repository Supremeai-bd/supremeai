"""K1.5 provider-key growth guard চুক্তি-টেস্ট (Unified-Key Plan)।

বাংলা: চার fail-closed নিয়ম (নতুন call-site, pending-বৃদ্ধি, chokepoint-drift,
মোট-বৃদ্ধি) + shrink-পাস + fail-closed baseline-অনুপস্থিতি — সব hermetic
(tmp fixture roots; মূল রিপো স্পর্শ নয়)। এই টেস্ট parity-guard ঋণ মেটায়।
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
GUARD = REPO_ROOT / "scripts" / "ci" / "provider_key_growth_guard.py"

sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))

from provider_key_growth_guard import check_growth  # noqa: E402


def _base() -> dict:
    return {
        "totals": {"files_with_provider_keys": 2, "pending_migration": 1, "roles": {"send": 2}},
        "files": [
            {"path": "svc/a.py", "role": "send", "providers": ["openai"], "chokepoint": False},
            {"path": "core/llm/llm_gateway/r.py", "role": "send", "providers": ["openai"], "chokepoint": True},
        ],
        "pending_migration_paths": ["svc/a.py"],
    }


def test_unchanged_and_shrink_pass():
    ok, fails = check_growth(_base(), json.loads(json.dumps(_base())))
    assert ok, fails
    shrunk = _base()
    shrunk["files"] = [f for f in shrunk["files"] if f["chokepoint"]]
    shrunk["totals"] = {"files_with_provider_keys": 1, "pending_migration": 0, "roles": {"send": 1}}
    shrunk["pending_migration_paths"] = []
    ok, fails = check_growth(_base(), shrunk)
    assert ok, f"shrink must pass: {fails}"


def test_four_fail_closed_rules():
    grown = _base()
    grown["files"].append({"path": "new/b.py", "role": "send", "providers": [], "chokepoint": False})
    ok, fails = check_growth(_base(), grown)
    assert not ok and any("NEW key call-site" in f for f in fails)

    grown = _base()
    grown["totals"]["pending_migration"] = 2
    ok, fails = check_growth(_base(), grown)
    assert not ok and any("pending_migration grew" in f for f in fails)

    grown = _base()
    grown["files"] = [f for f in grown["files"] if not f["chokepoint"]]
    grown["files"].append({"path": "other/c.py", "role": "send", "providers": [], "chokepoint": True})
    ok, fails = check_growth(_base(), grown)
    assert not ok and any("chokepoint set drifted" in f for f in fails)

    grown = _base()
    grown["totals"]["files_with_provider_keys"] = 3
    ok, fails = check_growth(_base(), grown)
    assert not ok and any("grew" in f for f in fails)


def test_run_guard_fails_closed_without_baseline(tmp_path: Path):
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))
    from provider_key_growth_guard import run_guard

    ok, fails = run_guard(tmp_path, tmp_path / "absent.json")
    assert not ok and "baseline missing" in fails[0]


def test_self_test_and_live_repo_green():
    proc = subprocess.run([sys.executable, str(GUARD), "--self-test"], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    live = subprocess.run([sys.executable, str(GUARD)], capture_output=True, text=True, timeout=300, cwd=REPO_ROOT)
    assert live.returncode == 0, live.stdout + live.stderr
