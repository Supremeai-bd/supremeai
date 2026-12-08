"""Every job that uses a local action (``uses: ./...``) must check out the repo first.

বাংলা মন্তব্য: GitHub লোকাল composite action-এর action.yml workspace থেকে পড়ে — checkout-এর
আগে `uses: ./.github/actions/...` দিলে job শুরুতেই "Can't find 'action.yml'" দিয়ে মরে।
python-setup action নিজে checkout করে বলে ভুলটা চোখে পড়ে না; 2026-12-08 nightly-তে
ops-maintenance-এর ৪টা job (platform-sweep, platform-deep-audit, graph-health-sweep,
daily-10am-bdt-health-report) এভাবেই লাল ছিল।
"""

from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOWS = sorted((Path(__file__).resolve().parents[1] / ".github" / "workflows").glob("*.y*ml"))


def local_action_before_checkout(workflow: dict) -> list[str]:
    offenders: list[str] = []
    for job_id, job in (workflow.get("jobs") or {}).items():
        checked_out = False
        for index, step in enumerate(job.get("steps") or []):
            uses = str(step.get("uses") or "")
            if uses.startswith("actions/checkout@"):
                path = (step.get("with") or {}).get("path")
                checked_out = checked_out or not path
            elif uses.startswith("./") and not checked_out:
                offenders.append(f"{job_id}: step {index} uses {uses} before checkout")
    return offenders


@pytest.mark.parametrize("workflow_path", WORKFLOWS, ids=lambda p: p.name)
def test_local_actions_are_loaded_after_checkout(workflow_path):
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8")) or {}
    assert local_action_before_checkout(workflow) == []


def test_detector_catches_the_regression_and_respects_checkout_path():
    broken = {"jobs": {"j": {"steps": [{"uses": "./.github/actions/python-setup"}]}}}
    assert local_action_before_checkout(broken) == ["j: step 0 uses ./.github/actions/python-setup before checkout"]

    sub_path = {"jobs": {"j": {"steps": [
        {"uses": "actions/checkout@abc", "with": {"path": "other"}},
        {"uses": "./.github/actions/python-setup"},
    ]}}}
    assert len(local_action_before_checkout(sub_path)) == 1

    fixed = {"jobs": {"j": {"steps": [{"uses": "actions/checkout@abc"}, {"uses": "./.github/actions/x"}]}}}
    assert local_action_before_checkout(fixed) == []
