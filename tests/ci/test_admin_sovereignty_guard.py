"""Regression tests for ``admin_sovereignty_guard`` pure decision functions.

`scripts/ci/admin_sovereignty_guard.py` enforces the authority boundary: admin-only
issues are reserved for humans, and swarm agents may only claim issues inside their
allowed domains. Its decision functions are pure and fail-closed, so their behaviour
must stay locked down reproducibly (stdlib only; importlib-loaded — never imports
`core.agents` — hermetic and sandbox-runnable). Extends coverage of the existing
guard; does not reimplement its logic (#2496).
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "ci" / "admin_sovereignty_guard.py"


def _load():
    spec = importlib.util.spec_from_file_location("admin_sovereignty_ut", GUARD)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("admin_sovereignty_ut", mod)
    spec.loader.exec_module(mod)
    return mod


_mod = _load()
is_admin_only = _mod.is_admin_only
extract_domain_from_labels = _mod.extract_domain_from_labels
domain_scope_decision = _mod.domain_scope_decision
quarantine_decision = _mod.quarantine_decision
filter_pick_next = _mod.filter_pick_next
work_queue_marking = _mod.work_queue_marking
ci_claim_gate = _mod.ci_claim_gate
ADMIN_ONLY = _mod.ADMIN_ONLY_LABEL


def test_is_admin_only_is_case_insensitive_and_fail_closed():
    assert is_admin_only([ADMIN_ONLY]) is True
    assert is_admin_only([ADMIN_ONLY.upper()]) is True
    assert is_admin_only(["domain:ci", "area:security"]) is False
    assert is_admin_only([]) is False
    # fail-closed: a non-list / None input is rejected (raises) rather than
    # silently passing the admin-only check.
    with pytest.raises(ValueError):
        is_admin_only(None)


def test_extract_domain_from_labels_handles_prefixes_and_none():
    assert extract_domain_from_labels(["domain:foo", "x"]) == "foo"
    assert extract_domain_from_labels(["repo:bar"]) == "bar"
    assert extract_domain_from_labels(["Domain:Foo"]) == "foo"  # lower-cased
    assert extract_domain_from_labels(["area:ci"]) is None
    assert extract_domain_from_labels(None) is None
    assert extract_domain_from_labels("not-a-list") is None


def test_domain_scope_decision_is_fail_closed_without_domain():
    dec = domain_scope_decision(None, ["ci"], 42)
    assert dec.allowed is False
    assert dec.execution_lane == _mod.LANE_SWARM
    assert "DOMAIN_MISMATCH" in dec.code


def test_domain_scope_decision_grants_within_scope_and_denies_outside():
    grant = domain_scope_decision("ci", ["ci", "security"], 7)
    assert grant.allowed is True
    assert "within agent scope" in grant.message

    deny = domain_scope_decision("billing", ["ci", "security"], 8)
    assert deny.allowed is False
    assert "cannot claim domain" in deny.message


def test_quarantine_decision_blocks_admin_only_first():
    dec = quarantine_decision([ADMIN_ONLY], 1)
    assert dec.allowed is False
    assert dec.execution_lane == _mod.LANE_ADMIN
    assert "ADMIN_ONLY" in dec.code

    # domain mismatch still denied (fail-closed) when scope supplied
    dec2 = quarantine_decision([], 2, issue_domain="billing", agent_allowed_domains=["ci"])
    assert dec2.allowed is False

    ok = quarantine_decision([], 3, issue_domain="ci", agent_allowed_domains=["ci"])
    assert ok.allowed is True


def test_filter_pick_next_quarantines_admin_and_malformed():
    candidates = [
        {"number": 1, "labels": [ADMIN_ONLY]},
        {"number": 2, "labels": ["domain:ci"]},
        {"number": "bad", "labels": ["domain:ci"]},  # non-int number -> malformed
        "not-a-mapping",  # malformed
    ]
    eligible, quarantined = filter_pick_next(candidates)
    nums = [c["number"] for c in eligible]
    assert nums == [2], nums
    assert len(quarantined) == 3  # admin + 2 malformed
    reasons = {q["reason"] for q in quarantined}
    assert ADMIN_ONLY in reasons


def test_work_queue_marking_contract():
    admin = work_queue_marking([ADMIN_ONLY])
    assert admin == {"claimable": False, "executionLane": _mod.LANE_ADMIN}

    swarm = work_queue_marking(["domain:ci"])
    assert swarm == {"claimable": True, "executionLane": _mod.LANE_SWARM}


def test_ci_claim_gate_blocks_agent_closing_admin_only():
    blocked, msg = ci_claim_gate(opener_is_agent=True, closes_issue_labels=[ADMIN_ONLY], issue_number=5)
    assert blocked is False
    assert "admin-only" in msg.lower()

    allow_human = ci_claim_gate(opener_is_agent=False, closes_issue_labels=[ADMIN_ONLY])
    assert allow_human == (True, "CI claim gate: allow")

    allow_agent_normal = ci_claim_gate(opener_is_agent=True, closes_issue_labels=["domain:ci"])
    assert allow_agent_normal == (True, "CI claim gate: allow")
