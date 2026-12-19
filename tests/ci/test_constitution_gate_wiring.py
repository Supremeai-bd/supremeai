"""Constitution gates tell the truth about who enforces them (#1580 audit → rules-reorg).

বাংলা: rules.yml-এর `gates:` থেকে AGENTS.md-র "System যা আটকাবে" টেবিল জেনারেট হয় — এজেন্টরা
এটাকেই সত্য ধরে। আগে ১২টি gate অস্তিত্বহীন pr.yml/main.yml দিয়ে `wired: true` দাবি করত।
এখন প্রতিটি gate-এর `status` আছে, আর এই টেস্ট প্রতিটির দাবি যাচাই করে:
  enforced    → wired=true, workflow ফাইল আছে, তার নির্দিষ্ট `job`-এ `enforcer` কমান্ড সত্যিই আছে
  superseded  → wired=false, `superseded_by` লেখা, workflow ফাইল (প্রতিস্থাপক) এই repo-তে আছে
  public_only → wired=false, repo = supremeai-public, `enforcer` উল্লেখিত
  advisory    → wired=false, `job`-এর যে step `enforcer` চালায় তার env-এ SYSTEM_GATES_MODE=warn (warn-only প্রমাণিত)
  planned     → wired=false, `planned` নোট আছে
enforced step-এ SYSTEM_GATES_MODE=warn থাকলে সেটা নীরবে advisory — তাই সেটাও ফেল।
Offline, deterministic: শুধু ফাইল পড়া (public repo-র উপস্থিতি লাইভ যাচাই এখানে নয়)।
"""

from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / ".github" / "constitution" / "rules.yml"
WORKFLOWS = ROOT / ".github" / "workflows"
STATUSES = {"enforced", "advisory", "superseded", "public_only", "planned"}
PUBLIC_REPO = "Supremeai-bd/supremeai-public"


def _gates() -> dict:
    return (yaml.safe_load(RULES.read_text(encoding="utf-8")) or {}).get("gates") or {}


def _enforcer_steps(gate_id: str, gate: dict) -> list[dict]:
    workflow = WORKFLOWS / str(gate.get("workflow", ""))
    assert workflow.is_file(), f"{gate_id}: {workflow.name} does not exist"
    data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    job = (data.get("jobs") or {}).get(gate.get("job"))
    assert job, f"{gate_id}: job {gate.get('job')!r} not found in {workflow.name}"
    steps = [s for s in job.get("steps", []) if str(gate.get("enforcer")) in str(s.get("run", ""))]
    assert steps, f"{gate_id}: {workflow.name}:{gate.get('job')} never runs {gate.get('enforcer')!r}"
    return steps


def _warn_only(step: dict) -> bool:
    env = step.get("env") or {}
    return str(env.get("SYSTEM_GATES_MODE", "")).strip().lower() == "warn" or bool(step.get("continue-on-error"))


def test_rules_declare_gates():
    assert _gates(), "rules.yml must declare the gates table AGENTS.md renders"


@pytest.mark.parametrize("gate_id", sorted(_gates()))
def test_gate_status_claim_is_true(gate_id):
    gate = _gates()[gate_id]
    status = gate.get("status")
    assert status in STATUSES, f"{gate_id}: status must be one of {sorted(STATUSES)}, got {status!r}"
    assert bool(gate.get("wired")) is (status == "enforced"), f"{gate_id}: wired must be true iff enforced"

    if status == "enforced":
        steps = _enforcer_steps(gate_id, gate)
        assert not any(_warn_only(s) for s in steps), f"{gate_id}: claims enforced but its step is warn-only"
    elif status == "advisory":
        steps = _enforcer_steps(gate_id, gate)
        assert all(_warn_only(s) for s in steps), f"{gate_id}: advisory gate step must be warn-only"
        assert str(gate.get("advisory_reason", "")).strip(), f"{gate_id}: advisory_reason required"
    elif status == "superseded":
        assert str(gate.get("superseded_by", "")).strip(), f"{gate_id}: superseded_by required"
        assert (WORKFLOWS / str(gate.get("workflow", ""))).is_file(), (
            f"{gate_id}: superseding workflow {gate.get('workflow')} missing from this repo"
        )
    elif status == "public_only":
        assert gate.get("repo") == PUBLIC_REPO, f"{gate_id}: public_only gates must name {PUBLIC_REPO}"
        assert str(gate.get("enforcer", "")).strip(), f"{gate_id}: enforcer required"
    else:
        assert str(gate.get("planned", "")).strip(), f"{gate_id}: planned note required"


def test_test_guard_is_enforced_in_guardian_preflight():
    """Bangla (queue retired): the guardian-preflight wiring retired with the PR-queue lane;
    test_guard policy is superseded into ci-pr.yml's guards suite + gates library tests."""
    gate = _gates()["test_guard_gate"]
    assert gate.get("status") == "superseded" and gate.get("wired") is False


def test_predecessor_gate_blocks_in_guardian_preflight():
    """Bangla (queue retired): same retirement as test_guard - superseded into ci-pr.yml + library."""
    gate = _gates()["predecessor_gate"]
    assert gate.get("status") == "superseded" and gate.get("wired") is False
    policy = (yaml.safe_load(RULES.read_text(encoding="utf-8")) or {}).get("predecessor_policy") or {}
    assert policy.get("hold_satisfies_gate") is False


def test_test_guard_watches_the_ratchet_baseline():
    """বাংলা: shrink-only known-red baseline বাড়ানো = টেস্ট চুপচাপ লাল-গ্রহণ; Test Guard সেটা দেখে।"""
    policy = (yaml.safe_load(RULES.read_text(encoding="utf-8")) or {}).get("test_guard_policy") or {}
    assert "config/ci/full-suite-baseline.json" in (policy.get("ratchet_baselines") or [])
    assert (ROOT / "config" / "ci" / "full-suite-baseline.json").is_file()
    assert policy.get("lowered_thresholds") == "block"

def test_test_guard_allows_deleted_test_when_source_deleted_too():
    """Source deleted => test deletion is legitimate cleanup; source still present => block."""
    import sys
    sys.path.insert(0, str(ROOT / ".github/scripts"))
    from constitution.gates import evaluate_test_guard, DEFAULT_TEST_GUARD_POLICY

    files = [
        {"filename": "core/tests/engine/test_smart_router.py", "status": "removed", "patch": "-def test_x():\n-  pass\n"},
        {"filename": "core/engine/smart_router.py", "status": "removed"},
    ]
    ok, msg = evaluate_test_guard(files, DEFAULT_TEST_GUARD_POLICY)
    assert ok, msg

    bad = [{"filename": "core/tests/engine/test_smart_router.py", "status": "removed", "patch": "-def test_x():\n-  pass\n"}]
    ok2, msg2 = evaluate_test_guard(bad, DEFAULT_TEST_GUARD_POLICY)
    assert not ok2
    assert "test file(s) deleted" in msg2
