"""Constitution gates may only claim `wired: true` when CI really runs them (#1580 audit).

বাংলা: rules.yml-এর `gates:` থেকে AGENTS.md-র "System যা আটকাবে" টেবিল জেনারেট হয় — এজেন্টরা
এটাকেই সত্য ধরে। আগে ১২টি gate `wired: true` + `workflow: pr.yml/main.yml/branch-creation-guard.yml`
দাবি করত, অথচ ঐ workflow-গুলো নেই এবং কেউ gates.py চালায় না। এই টেস্ট নিশ্চিত করে:
wired=true হলে নামকৃত workflow ফাইল আছে এবং সেটি gate-এর enforcer স্ক্রিপ্ট আসলেই চালায়।
Offline, deterministic: শুধু ফাইল পড়া।
"""

from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / ".github" / "constitution" / "rules.yml"
WORKFLOWS = ROOT / ".github" / "workflows"

# enforcer স্ক্রিপ্টের যেকোনো একটি workflow-এ উল্লেখ থাকলেই "চালায়" ধরা হয়।
ENFORCER_MARKERS = (
    "constitution/gates.py",
    "constitution.gates",
    "branch_creation_guard.py",
    "audit_suite.py",
)


def _gates() -> dict:
    return (yaml.safe_load(RULES.read_text(encoding="utf-8")) or {}).get("gates") or {}


def test_rules_declare_gates():
    assert _gates(), "rules.yml must declare the gates table AGENTS.md renders"


@pytest.mark.parametrize("gate_id", sorted(_gates()))
def test_wired_gate_has_real_workflow_that_runs_an_enforcer(gate_id):
    gate = _gates()[gate_id]
    if not gate.get("wired"):
        # চুক্তি-মাত্র gate: টেবিলে সৎভাবে "Not wired in CI" দেখাতে হবে।
        assert str(gate.get("enforced_by", "")).startswith("Not wired in CI"), gate_id
        return
    workflow = WORKFLOWS / str(gate.get("workflow", ""))
    assert workflow.is_file(), f"{gate_id}: wired=true but {workflow.name} does not exist"
    text = workflow.read_text(encoding="utf-8")
    assert any(m in text for m in ENFORCER_MARKERS), (
        f"{gate_id}: wired=true but {workflow.name} never runs a constitution enforcer"
    )
