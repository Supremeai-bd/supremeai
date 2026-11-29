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


def _ledger() -> dict:
    """pytest-fixture ledger — self-test-এর base থেকে ইচ্ছাকৃত ভিন্ন গঠন
    (৩ ফাইল, read+config মিশ্রিত, ভিন্ন পাথ): same contract, different shape —
    duplicate-regression guard কখনো fixture-জুটিকে clone দেখবে না।"""
    return {
        "totals": {"files_with_provider_keys": 3, "pending_migration": 2, "roles": {"send": 1, "read": 1, "config": 1}},
        "files": [
            {"path": "ops/writer.py", "role": "send", "providers": ["groq"], "chokepoint": False},
            {"path": "ops/reader.py", "role": "read", "providers": ["gemini"], "chokepoint": False},
            {"path": "infrastructure/edge-gateway/src/lib/providerVault.ts", "role": "send", "providers": ["groq"], "chokepoint": True},
        ],
        "pending_migration_paths": ["ops/writer.py", "ops/reader.py"],
    }


def test_unchanged_and_shrink_pass():
    ok, fails = check_growth(_ledger(), json.loads(json.dumps(_ledger())))
    assert ok, fails
    shrunk = _ledger()
    shrunk["files"] = [f for f in shrunk["files"] if f["chokepoint"]]
    shrunk["totals"] = {"files_with_provider_keys": 1, "pending_migration": 0, "roles": {"send": 1}}
    shrunk["pending_migration_paths"] = []
    ok, fails = check_growth(_ledger(), shrunk)
    assert ok, f"shrink must pass: {fails}"


def test_four_fail_closed_rules():
    grown = _ledger()
    grown["files"].append({"path": "extra/new.py", "role": "send", "providers": [], "chokepoint": False})
    ok, fails = check_growth(_ledger(), grown)
    assert not ok and any("NEW key call-site" in f for f in fails)

    grown = _ledger()
    grown["totals"]["pending_migration"] = 3
    ok, fails = check_growth(_ledger(), grown)
    assert not ok and any("pending_migration grew" in f for f in fails)

    grown = _ledger()
    grown["files"] = [f for f in grown["files"] if not f["chokepoint"]]
    grown["files"].append({"path": "elsewhere/d.py", "role": "send", "providers": [], "chokepoint": True})
    ok, fails = check_growth(_ledger(), grown)
    assert not ok and any("chokepoint set drifted" in f for f in fails)

    grown = _ledger()
    grown["totals"]["files_with_provider_keys"] = 4
    ok, fails = check_growth(_ledger(), grown)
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
