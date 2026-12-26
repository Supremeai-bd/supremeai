"""Python setup composite এবং caller checkout contract (offline YAML)।"""

import re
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
    # C2 (#2076): ভার্সনের একমাত্র উৎস .python-version — ইনপুট নেই, লিটারাল নেই।
    assert "python-version" not in inputs
    assert steps[1]["with"]["python-version-file"] == ".python-version"
    assert "python-version" not in steps[1]["with"]
    assert "3.12" not in ACTION.read_text()


def test_callers_keep_their_checkout_and_do_not_repeat_it():
    """প্রতিটি caller-এর আগে নিজের checkout, আর **সবাই একই** Python-এ।

    বাংলা (অডিট ২০২৬-১২-০৯, P0-২): আগে এই টেস্টটি ভার্সনগুলো হুবহু লিখে রাখত
    ("platform-sweep": "3.11", "graph-health-sweep": "3.12" ...) — অর্থাৎ
    শাখা-বিভাজনটাই চুক্তি বনে গিয়েছিল। ফলে ৩.১১-৩.১২ ড্রিফট ধরা পড়ত না,
    বরং **পাহারা** পেত। এখন একটাই ভার্সন, আর সেটি প্রোডাকশন ইমেজ থেকেই।
    """
    workflow = nightly_workflow()
    docker = (ROOT / "apps" / "core" / "Dockerfile").read_text(encoding="utf-8")
    canonical = re.search(
        r"^FROM\s+python:(\d+\.\d+)", docker, flags=re.MULTILINE
    ).group(1)
    # C2 (#2076): একমাত্র CI উৎস .python-version — canonical (Dockerfile)-এর সাথে মিল।
    assert (ROOT / ".python-version").read_text(encoding="utf-8").strip() == canonical
    job_ids = [
        "platform-sweep",
        "platform-deep-audit",
        "graph-health-sweep",
        "daily-10am-bdt-health-report",
        "daily-key-health-sweep",
        "free-tier-watch",
        "zero-cost-capacity-probe",
        "ecosystem-scout",
    ]
    for job_id in job_ids:
        steps = workflow["jobs"][job_id]["steps"]
        index = next(
            i
            for i, s in enumerate(steps)
            if s.get("uses") == "./.github/actions/python-setup"
        )
        checkout = steps[index - 1]
        setup = steps[index]
        assert checkout["uses"] == CHECKOUT_PIN
        assert checkout["with"]["persist-credentials"] is False
        # C2 (#2076): ভার্সন লাইন নেই — composite .python-version থেকে নেয়।
        assert setup["with"] == {"checkout": "false"}, (job_id)


def test_main_checkout_remains_a_rollout_exception():
    steps = nightly_workflow()["jobs"]["stale-mutex"]["steps"]
    assert steps[0]["with"]["ref"] == "refs/heads/main"
    assert steps[0]["with"]["persist-credentials"] is False
    # C2 (#2076): setup এখন composite; main-checkout অক্ষত (দ্বিতীয় checkout নেই)।
    assert steps[1]["uses"] == "./.github/actions/python-setup"
    assert steps[1]["with"] == {"checkout": False}


def test_python_version_single_source_holds():
    """একমাত্র উৎস .python-version; কোনো workflow/composite-এ ভার্সন লেখা নেই (#2076)।"""
    docker = (ROOT / "apps" / "core" / "Dockerfile").read_text(encoding="utf-8")
    canonical = re.search(
        r"^FROM\s+python:(\d+\.\d+)", docker, flags=re.MULTILINE
    ).group(1)
    assert (ROOT / ".python-version").read_text(encoding="utf-8").strip() == canonical

    offenders: list[str] = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), 1
        ):
            if "PYTHON_VERSION" in line or "python-setup" in line:
                continue  # env-কপি বা composite-কল — উভয়েরই ভার্সন-লাইন নেই
            if "python-version" in line:
                offenders.append(f"{path.name}:{lineno}: {line.strip()}")
            if re.match(r"^\s*PYTHON_VERSION:", line):
                offenders.append(f"{path.name}:{lineno}: env copy {line.strip()}")
    assert offenders == [], f"inline/env python-version copies remain: {offenders}"

    for rel in (
        ".github/actions/python-setup/action.yml",
        ".github/actions/setup-backend/action.yml",
        ".github/actions/deep-audit/action.yml",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"default:\s*['\"]?\d+\.\d+", text), rel
        assert not re.search(r"^\s*python-version:\s*['\"]?\d", text, re.MULTILINE), rel
