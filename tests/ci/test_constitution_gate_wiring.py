"""Constitution gates tell the truth about who enforces them (#1580 audit → rules-reorg).

বাংলা: rules.yml-এর `gates:` থেকে AGENTS.md-র "System যা আটকাবে" টেবিল জেনারেট হয় — এজেন্টরা
এটাকেই সত্য ধরে। আগে ১২টি gate অস্তিত্বহীন pr.yml/main.yml দিয়ে `wired: true` দাবি করত।
এখন প্রতিটি gate-এর `status` আছে, আর এই টেস্ট প্রতিটির দাবি যাচাই করে:
  enforced    → wired=true, workflow ফাইল আছে, তার নির্দিষ্ট `job`-এ `enforcer` কমান্ড সত্যিই আছে
  superseded  → wired=false, `superseded_by` লেখা, workflow ফাইল (প্রতিস্থাপক) এই repo-তে আছে
  public_only → wired=false, repo = supremeai-public, `enforcer` উল্লেখিত
  planned     → wired=false, `planned` নোট আছে
Offline, deterministic: শুধু ফাইল পড়া (public repo-র উপস্থিতি লাইভ যাচাই এখানে নয়)।
"""

from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / ".github" / "constitution" / "rules.yml"
WORKFLOWS = ROOT / ".github" / "workflows"
STATUSES = {"enforced", "superseded", "public_only", "planned"}
PUBLIC_REPO = "Supremeai-bd/supremeai-public"


def _gates() -> dict:
    return (yaml.safe_load(RULES.read_text(encoding="utf-8")) or {}).get("gates") or {}


def test_rules_declare_gates():
    assert _gates(), "rules.yml must declare the gates table AGENTS.md renders"


@pytest.mark.parametrize("gate_id", sorted(_gates()))
def test_gate_status_claim_is_true(gate_id):
    gate = _gates()[gate_id]
    status = gate.get("status")
    assert status in STATUSES, f"{gate_id}: status must be one of {sorted(STATUSES)}, got {status!r}"
    assert bool(gate.get("wired")) is (status == "enforced"), f"{gate_id}: wired must be true iff enforced"

    if status == "enforced":
        workflow = WORKFLOWS / str(gate.get("workflow", ""))
        assert workflow.is_file(), f"{gate_id}: enforced but {workflow.name} does not exist"
        data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
        job = (data.get("jobs") or {}).get(gate.get("job"))
        assert job, f"{gate_id}: job {gate.get('job')!r} not found in {workflow.name}"
        runs = "\n".join(str(step.get("run", "")) for step in job.get("steps", []))
        assert str(gate.get("enforcer")) in runs, (
            f"{gate_id}: {workflow.name}:{gate.get('job')} never runs {gate.get('enforcer')!r}"
        )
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
    """বাংলা: মালিকের সিদ্ধান্ত (2026-12-04) — test_guard_gate আসলেই PR আটকায়; নীরবে নামানো যাবে না।"""
    gate = _gates()["test_guard_gate"]
    assert gate.get("status") == "enforced"
    assert gate.get("job") == "guardian-preflight"
