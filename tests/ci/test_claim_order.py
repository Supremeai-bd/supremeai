"""#2049 step E — one SSOT claim order for next_claimable.sh, acquire_role_slot and issue_queue_manager.

বাংলা: মূল রিগ্রেশন — `status:claimed` ইস্যুকে "খালি" ধরা (২০২৬-১২-১০-এ claimed P0 #2075-এ "CLAIM THIS")।
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess  # nosec B404 - tests run the real script with a fake gh
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import claim_order  # noqa: E402
from claim_order import ClaimPolicy, claim_queue  # noqa: E402


def issue(number, *labels, created="2026-12-01T00:00:00Z", title="t"):
    return {"number": number, "title": title, "createdAt": created, "labels": [{"name": n} for n in labels]}


@pytest.fixture(scope="module")
def policy():
    return ClaimPolicy.load()


def test_policy_is_derived_from_the_generated_ssot(policy):
    data = json.loads(claim_order.POLICY_JSON.read_text(encoding="utf-8"))
    assert policy.priorities == tuple(data["human"]["priority"])
    assert "status:claimed" in policy.claimed          # live claim label
    assert "status:in-progress" in policy.claimed      # retired alias still in the field
    assert "status:unclaimed" not in policy.claimed
    assert "status:runway" not in policy.claimed       # dispatch signal, not ownership
    assert policy.canonical("P1-major") == "P1-high"


def test_unreadable_ssot_falls_back_conservatively(tmp_path):
    bad = tmp_path / "policy.json"
    bad.write_text("{not json", encoding="utf-8")
    fallback = ClaimPolicy.load(bad)
    assert fallback.is_claimed(["status:claimed"]) and fallback.is_claimed(["status:in-progress"])
    assert fallback.priority([]) == "P3-low"


def test_claimed_has_pr_ledger_never_offered(policy):
    issues = [
        issue(2075, "P0-critical", "status:claimed"),       # the live 2026-12-10 regression
        issue(2070, "P1-high", "status:claimed"),
        issue(10, "P0-critical", "status:in-progress"),
        issue(11, "P0-critical", "has-pr", "status:unclaimed"),
        issue(12, "P0-critical", "type:ledger"),
        issue(13, "P0-critical", title="PRIORITY-QUEUE-LEDGER"),
        issue(2049, "P1-high", "status:unclaimed"),
    ]
    assert [i["number"] for i in claim_queue(issues, "ci", policy)] == [2049]


def test_gspq_order_alias_and_unlabeled_last(policy):
    issues = [
        issue(1, created="2026-01-01T00:00:00Z"),                      # unlabeled → lowest, never jumps
        issue(2, "P2-medium"),
        issue(3, "group:step-3", "seq:2", "P2-medium"),
        issue(4, "P1-major", created="2026-12-05T00:00:00Z"),          # retired alias == P1-high
        issue(5, "P1-high", created="2026-12-02T00:00:00Z"),
        issue(6, "group:step-2", "seq:3", "P1-high"),
        issue(7, "group:step-2", "seq:1", "P2-medium"),
        issue(8, "P0-critical", created="2026-12-09T00:00:00Z"),
        issue(9, "P3-low", "P0-critical"),                              # highest label wins
    ]
    assert [i["number"] for i in claim_queue(issues, None, policy)] == [9, 8, 7, 6, 5, 4, 3, 2, 1]


def test_lane_takes_own_handoff_and_generic_pool(policy):
    issues = [issue(1, "handoff:coder"), issue(2, "handoff:ci"), issue(3)]
    assert [i["number"] for i in claim_queue(issues, "ci", policy)] == [2, 3]
    assert [i["number"] for i in claim_queue(issues, None, policy)] == [1, 2, 3]


def test_next_claimable_sh_uses_shared_order(tmp_path):
    payload = [issue(2075, "P0-critical", "status:claimed", title="claimed P0"),
               issue(2049, "P1-high", "status:unclaimed", title="free P1"),
               issue(1, "P1-major", "has-pr", title="has pr")]
    data = tmp_path / "issues.json"
    data.write_text(json.dumps(payload), encoding="utf-8")
    fake = tmp_path / "gh"
    fake.write_text(f"#!/bin/sh\ncat '{data}'\n", encoding="utf-8")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    out = subprocess.run(["bash", str(ROOT / "scripts/agents/next_claimable.sh"), "ci", "5"],  # nosec B603 B607
                         capture_output=True, text=True, env=env, check=True).stdout
    assert "2049" in out and "CLAIM THIS" in out
    assert "2075" not in out and "has pr" not in out
    assert "ISSUE_PRIORITY_POLICY" not in out


def test_acquire_role_slot_skips_claimed(monkeypatch, policy):
    sys.path.insert(0, str(ROOT / "scripts" / "agents"))
    mod = importlib.import_module("acquire_role_slot")
    payload = [issue(2075, "P0-critical", "status:claimed"), issue(2049, "P1-high", "handoff:ci")]

    class Done:
        stdout = json.dumps(payload)

    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: Done())
    assert mod.find_next_unclaimed_issue("ci")["number"] == 2049
    assert mod.find_next_unclaimed_issue("coder") is None


def test_issue_queue_manager_metadata_reads_ssot():
    mod = importlib.import_module("issue_queue_manager")
    meta = mod.parse_metadata(issue(5, "P1-major", "status:claimed", "group:step-2", "seq:4"))
    assert (meta["priority"], meta["is_claimed"], meta["group"], meta["seq"]) == ("P1-high", True, "step-2", 4)
    assert mod.parse_metadata(issue(6))["priority"] == "P3-low"
    assert mod.parse_metadata(issue(7, "P2-medium", "P0-critical"))["priority"] == "P0-critical"


def test_future_retired_claim_name_still_counts_as_claimed(tmp_path):
    synthetic = {"human": {"priority": ["P0", "P1"]}, "aliases": {"prio:urgent": "P0"}, "lifecycle": {
        "status:owned": {"axis": "claim", "protected": True, "status": "live"},
        "status:taken": {"axis": "claim", "status": "retired", "replaces": "status:owned"},
        "status:free": {"axis": "claim", "protected": False, "status": "live"}}}
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(synthetic), encoding="utf-8")
    custom = ClaimPolicy.load(path)
    assert custom.is_claimed(["Status:Taken"]) and not custom.is_claimable(["status:taken"])
    assert not custom.is_claimed(["status:free"])
    assert custom.priority(["prio:urgent"]) == "P0" and custom.priority([]) == "P1"
