"""Python setup composite এবং caller checkout contract (offline YAML)।"""
from pathlib import Path

import yaml
from nightly_ops_support import nightly_workflow  # noqa: E402 — split nightly workflow loader

ROOT = Path(__file__).resolve().parents[2]
ACTION = ROOT / ".github/actions/python-setup/action.yml"
WORKFLOW = ROOT / ".github/workflows/ops-maintenance.yml"
CHECKOUT_PIN = "actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09"
PYTHON_PIN = "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0"


def test_checkout_is_optional_and_default_preserves_existing_contract():
    action = yaml.safe_load(ACTION.read_text())
    inputs = action["inputs"]
    steps = action["runs"]["steps"]
    assert inputs["checkout"]["default"] == "true"
    assert steps[0]["uses"] == CHECKOUT_PIN
    assert steps[0]["if"] == "${{ inputs.checkout == 'true' }}"
    assert steps[0]["with"] == {
        "fetch-depth": "${{ inputs.fetch-depth }}",
        "persist-credentials": "${{ inputs.persist-credentials }}",
        "ref": "${{ inputs.ref }}",
    }
    assert steps[1]["uses"] == PYTHON_PIN
    assert "if" not in steps[1]
    assert steps[1]["with"]["python-version"] == "${{ inputs.python-version }}"


def test_callers_keep_their_checkout_and_do_not_repeat_it():
    workflow = nightly_workflow()
    versions = {
        "platform-sweep": "3.11",
        "platform-deep-audit": "3.11",
        "graph-health-sweep": "3.12",
        "daily-10am-bdt-health-report": "3.11",
        "daily-key-health-sweep": "3.12",
        "free-tier-watch": "3.12",
        "zero-cost-capacity-probe": "3.12",
        "ecosystem-scout": "3.12",
    }
    for job_id, version in versions.items():
        steps = workflow["jobs"][job_id]["steps"]
        index = next(i for i, s in enumerate(steps) if s.get("uses") == "./.github/actions/python-setup")
        checkout = steps[index - 1]
        setup = steps[index]
        assert checkout["uses"] == CHECKOUT_PIN
        assert checkout["with"]["persist-credentials"] is False
        assert setup["with"] == {"python-version": version, "checkout": "false"}


def test_main_checkout_remains_a_rollout_exception():
    steps = nightly_workflow()["jobs"]["stale-mutex"]["steps"]
    assert steps[0]["with"]["ref"] == "refs/heads/main"
    assert steps[0]["with"]["persist-credentials"] is False
    assert steps[1]["uses"] == PYTHON_PIN
