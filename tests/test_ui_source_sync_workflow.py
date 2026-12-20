"""বাংলা মন্তব্য: canonical source writer কেবল trusted private production lane-এ; PR বা payload code নয়।

**অডিট ২০২৬-১২-০৯ (নাইটলি লাল কারণ):** upstream-এ deploy mesh আলাদা reusable
workflow-এ ভাগ হয়েছে (#2019) — job-গুলো এখন
``.github/workflows/_cd-deploy.yml``-এ, আর gating/``needs`` থাকে caller-এ
(``unified-pipeline.yml`` → ``cd-deploy``)। এই ফাইলের টেস্টগুলো তখনো পুরনো
monolithic ফাইল পড়ত, ফলে ``KeyError: 'sync-ui-source'`` — কাজ বন্ধ না হলেও
সুরক্ষাটাই অন্ধ হয়ে গিয়েছিল: ওই production job-এর trusted-event ও
credential নিয়ম আর কেউ যাচাই করছিল না। নিচের টেস্টগুলো এখন দুই ফাইলই
সত্য অনুযায়ী পড়ে।
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

DEPLOY_WORKFLOW = ROOT / ".github/workflows/_cd-deploy.yml"
CALLER_WORKFLOW = ROOT / ".github/workflows/unified-pipeline.yml"


def job():
    """reusable workflow-এর ভিতরের job (`sync-ui-source`)।"""
    return yaml.safe_load(DEPLOY_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["sync-ui-source"]


def caller():
    """`unified-pipeline.yml`-এর caller job, যেটি deploy mesh ডাকে।"""
    return yaml.safe_load(CALLER_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["cd-deploy"]


def test_uses_existing_pipeline_and_upstream_verification():
    # needs ও gating caller-এ থাকে — reusable workflow-এর ভিতরে `needs` অকার্যকর।
    # বাংলা (#2531 fail-closed redesign): syntax-and-governance/edge-gateway আলাদা
    # needs থেকে সরানো হয়েছে — tested_sha == github.sha চেক resolve-execution-tier
    # ও fatal-gate ধরে রাখে, আর ci-pr.yml-এর গার্ড-লেন আলাদাভাবে চলে।
    assert {"resolve-execution-tier", "fatal-gate"} <= set(caller()["needs"])
    assert "syntax-and-governance-gate" not in caller()["needs"]
    assert "edge-gateway-gate" not in caller()["needs"]
    assert caller()["uses"] == "./.github/workflows/_cd-deploy.yml"
    assert job()["environment"] == "production"
    assert job()["permissions"] == {"contents": "read"}


def test_main_only_and_explicit_trusted_events_not_pr():
    # বাংলা (#2362): public-main-push dispatch এখন কেবল mirror-sync লেনের (public → public-mirror
    # auto-sync PR); deploy caller আর repository_dispatch পায় না — তাই payload-চালিত deploy পথ বন্ধ।
    # writer তখনই চলে যখন সেই mirror PR main-এ merge হয়ে সাধারণ push হয়।
    triggers = yaml.safe_load(CALLER_WORKFLOW.read_text(encoding="utf-8"))
    triggers = triggers.get("on", triggers.get(True))
    # বাংলা (#2362): workflow-level `on:`-এ repository_dispatch আছে (শুধু
    # public-main-push mirror-sync লেন); cd-deploy caller কখনো সেটি পায় না —
    # নিচের caller_condition অ্যাসার্টগুলোই payload-চালিত deploy পথ বন্ধ রাখে।
    caller_condition = caller()["if"]
    assert "github.ref == 'refs/heads/main'" in caller_condition
    assert "github.event_name == 'push'" in caller_condition
    assert "github.event_name == 'repository_dispatch'" not in caller_condition
    assert "github.event.action == 'public-main-push'" not in caller_condition
    assert "inputs.rollback_service == 'none'" in caller_condition
    assert "github.event_name == 'pull_request'" not in caller_condition

    # নিজের job-এও main-only (reusable workflow সরাসরি ডাকলেও যেন PR-এ না চলে)
    condition = job()["if"]
    assert "github.ref == 'refs/heads/main'" in condition
    assert "github.event_name == 'push'" in condition
    assert "github.event_name == 'pull_request'" not in condition
    assert "client_payload" not in condition


def test_serial_job_does_not_cancel_a_write_in_progress():
    assert job()["concurrency"] == {"group": "canonical-ui-source-production", "cancel-in-progress": False}


def test_checkout_does_not_persist_credentials_and_mutation_is_explicit():
    steps = job()["steps"]
    assert steps[0]["with"]["persist-credentials"] is False
    sync = next(step for step in steps if step.get("name") == "Sync and verify canonical English dictionary")
    assert sync["run"].rstrip().endswith("node infrastructure/edge-gateway/scripts/sync-ui-source.mjs --write")
    assert "scripts/runtime/infisical_bootstrap.py" in sync["run"]
