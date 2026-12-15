"""Deploy Reconciliation (issue #2342) — বিশুদ্ধ সিদ্ধান্ত-ফাংশনের offline টেস্ট।

লক করা গুণ:
  * match_watch — plan_render_deploys-এর মিল নীতি (watch/exclude/TOPOLOGY_FILES)
  * decide_service — in-sync / missed / no-deploy-yet / in-progress / unknown
  * লুপ-গার্ড — building ডিপ্লয় থাকলে নতুন force-deploy নয় (in-progress → apply স্কিপ)
  * deploy_record/deploy_commit — Render payload পার্সিং (ledger SHA উৎস)
"""

from __future__ import annotations

from scripts.ci import reconcile_deploy_ledger as ledger
from scripts.ci.plan_render_deploys import TOPOLOGY_FILES
from scripts.ci.render_trigger_deploy import deploy_commit, deploy_record


SPEC = {
    "core": {
        "watch_paths": ["core/**", "gateway/**"],
        "exclude_paths": ["gateway/tests/**"],
    },
    "mcp": {
        "watch_paths": ["mcp/**"],
    },
}


def test_match_watch_respects_watch_and_exclude():
    assert ledger.match_watch(SPEC["core"], "core/main.py")
    assert ledger.match_watch(SPEC["core"], "gateway/routes.py")
    assert not ledger.match_watch(SPEC["core"], "gateway/tests/test_x.py")  # exclude
    assert not ledger.match_watch(SPEC["core"], "docs/README.md")


def test_match_watch_topology_file_changes_trigger_every_service():
    sample = sorted(TOPOLOGY_FILES)[0]
    assert ledger.match_watch(SPEC["core"], sample)
    assert ledger.match_watch(SPEC["mcp"], sample)


def test_decide_service_in_sync_when_no_touching_commits():
    window = [("a" * 40, ["docs/README.md"])]
    status, touching = ledger.decide_service(SPEC["core"], {"status": "live"}, window)
    assert status == "in-sync"
    assert touching == []


def test_decide_service_missed_lists_touching_shas_newest_last():
    window = [("a" * 40, ["core/x.py"]), ("b" * 40, ["docs/README.md"]), ("c" * 40, ["gateway/y.py"])]
    status, touching = ledger.decide_service(SPEC["core"], {"status": "live"}, window)
    assert status == "missed"
    assert touching == ["a" * 40, "c" * 40]


def test_decide_service_no_deploy_yet():
    status, touching = ledger.decide_service(SPEC["mcp"], {}, [("a" * 40, ["mcp/x.ts"])])
    assert status == "no-deploy-yet"
    assert touching == ["a" * 40]


def test_loop_guard_in_progress_skips_redeploy():
    window = [("a" * 40, ["core/x.py"])]
    status, touching = ledger.decide_service(
        SPEC["core"], {"status": "build_in_progress", "commit": {"id": "z" * 40}}, window
    )
    assert status == "in-progress"
    assert touching == []  # apply-এর তালিকায় যাবে না


def test_deploy_record_and_commit_parse_render_payloads():
    payload = {"deploy": {"id": "d-1", "status": "live", "commit": {"id": "f" * 40}}}
    record = deploy_record(payload)
    assert record["id"] == "d-1"
    assert deploy_commit(record) == "f" * 40
    assert deploy_commit({"commitId": "e" * 40}) == "e" * 40
    assert deploy_commit({"status": "live"}) is None
    assert deploy_record("not-a-dict") == {}


def test_excluded_services_never_in_targets():
    assert "ci_runner" in ledger.EXCLUDED_SERVICES
    assert "ci-runner" in ledger.EXCLUDED_SERVICES
