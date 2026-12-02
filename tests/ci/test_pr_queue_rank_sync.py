"""PR queue rank-label sync guard — admin-visibility contract (rank in PR list).

বাংলা: rank-এখন labels-এ দৃশ্যমান হতে হবে (queue:rank-N / queue:needs-fix) — admin
HITL-অনুমোদন PR-লিস্টেই rank-অনুসারে করতে পারেন। গার্ড তিনটি চুক্তি লক করে:
(১) pure প্ল্যান-বিল্ডার সঠিক rank/status/স্টেল-label-আচরণ করে;
(২) sync-স্ক্রিপ্ট কিউ-SSOT + sync_pr_queue_labels.py-কে ব্যবহার করে (single-path);
(৩) ops-maintenance-এ sync-জব ওয়্যার্ড + স্ক্রিপ্ট-নিজে CI-টিয়ারে টেস্টেড।
"""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QUEUE = ROOT / "config" / "pr_pipeline_queue.yaml"
SCRIPT = ROOT / "scripts" / "ci" / "sync_pr_queue_labels.py"
OPS = ROOT / ".github" / "workflows" / "ops-maintenance.yml"
PIPELINE = ROOT / ".github" / "workflows" / "unified-pipeline.yml"


def _load_module():
    spec = importlib.util.spec_from_file_location("sync_pr_queue_labels", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("sync_pr_queue_labels", module)
    spec.loader.exec_module(module)
    return module


def test_rank_plan_assigns_positional_labels_and_status() -> None:
    m = _load_module()
    entries = [
        {"pr": 7, "repo": "supremeai", "status": "open"},
        {"pr": 9, "repo": "supremeai", "status": "needs-fix"},
        {"pr": 5, "repo": "supremeai-public"},
    ]
    pr_labels = {
        ("supremeai", 7): ["bug"],                 # বিদ্যমান non-queue label অক্ষত থাকবে
        ("supremeai", 9): ["queue:rank-9"],        # স্টেল rank → নতুন rank-2 + needs-fix
        ("supremeai-public", 5): [],               # cross-repo, লেবেল-শূন্য
    }
    plan = m.build_label_plan(entries, pr_labels)
    # rank = তালিকা-অবস্থান (dynamic) — 7→rank-1, 9→rank-2 (needs-fix label-সহ), 5→rank-3
    assert plan["set"][("supremeai", 7)] == ["bug", "queue:rank-1"]
    assert plan["set"][("supremeai", 9)] == ["queue:needs-fix", "queue:rank-2"]
    assert plan["set"][("supremeai-public", 5)] == ["queue:rank-3"]  # cross-repo
    assert "queue:needs-fix" in plan["ensure_labels"]


def test_rank_plan_clears_stale_labels_and_keeps_others() -> None:
    m = _load_module()
    entries = [{"pr": 7, "repo": "supremeai"}]  # কিউতে নেই: PR 8
    pr_labels = {
        ("supremeai", 7): ["bug", "queue:rank-4"],          # rank-৪ স্টেল → rank-1
        ("supremeai", 8): ["queue:rank-9", "enhancement"],  # কিউ-বহির্ভূত → queue:* সরে
    }
    plan = m.build_label_plan(entries, pr_labels)
    assert plan["set"][("supremeai", 7)] == ["bug", "queue:rank-1"]
    assert plan["set"][("supremeai", 8)] == ["enhancement"]


def test_sync_job_wired_in_ops_maintenance() -> None:
    raw = OPS.read_text(encoding="utf-8")
    assert "sync_pr_queue_labels.py" in raw, "ops-maintenance-এ rank-sync জব নেই"
    assert "pr-queue-rank-sync" in raw


def test_guard_itself_is_wired_into_ci() -> None:
    raw = PIPELINE.read_text(encoding="utf-8")
    assert raw.count("tests/ci/test_pr_queue_rank_sync.py") >= 2, (
        "গার্ড-টেস্ট অবশ্যই unified-pipeline.yml-এর pytest-লিস্টে (উভয় টিয়ার) যুক্ত থাকবে"
    )

def test_reconcile_drops_stale_adds_missing_orders_level_then_lowest_pr() -> None:
    m = _load_module()
    entries = [
        {"pr": 1127, "repo": "supremeai", "level": 1, "lane": "agent", "status": "open", "reason": "স্টেল"},
        {"pr": 1117, "repo": "supremeai", "level": 1, "lane": "bridge", "status": "open", "reason": "x"},
        {"pr": 1108, "repo": "supremeai", "level": 2, "lane": "bridge", "status": "open", "reason": "y"},
    ]
    live = {"supremeai": {1117, 1108, 1133}, "supremeai-public": {301}}
    new, report = m.reconcile_entries(entries, live)
    seq = [(e["repo"], e["pr"]) for e in new]
    assert seq == [
        ("supremeai", 1117),          # level 1 — স্টেল 1127 বাদ
        ("supremeai-public", 301),    # level 2, lowest-PR আগে
        ("supremeai", 1108),
        ("supremeai", 1133),          # কিউ-বহির্ভূত খোলা PR → auto-যোগ
    ]
    assert report["dropped"] == ["supremeai#1127"]
    assert report["added"] == ["supremeai#1133", "supremeai-public#301"]
    added = [e for e in new if e["pr"] == 1133][0]
    assert added["level"] == 2 and added["status"] == "open" and added["lane"] == "agent"


def test_reconcile_public_repo_entries_get_owner_merge_lane() -> None:
    m = _load_module()
    entries = [{"pr": 10, "repo": "supremeai", "level": 2, "status": "open"}]
    live = {"supremeai": {10}, "supremeai-public": {301}}
    new, _report = m.reconcile_entries(entries, live)
    seq = [(e["repo"], e["pr"]) for e in new]
    assert seq == [("supremeai", 10), ("supremeai-public", 301)]  # pr 10 < 301
    assert new[-1]["lane"] == "owner-merge"  # cross-repo ডিফল্ট-লেন


def test_reconcile_github_unavailable_is_fail_safe_noop() -> None:
    m = _load_module()
    entries = [{"pr": 7, "repo": "supremeai", "level": 1, "status": "open"}]
    new, report = m.reconcile_entries(entries, {"supremeai": None, "supremeai-public": None})
    assert new == entries
    assert not report["dropped"] and not report["added"] and not report["reordered"]


def test_reconcile_preserves_status_fix_note_and_reason() -> None:
    m = _load_module()
    entries = [
        {"pr": 9, "repo": "supremeai", "level": 2, "lane": "bridge", "status": "needs-fix", "fix_note": "cast bug", "reason": "x"},
        {"pr": 8, "repo": "supremeai", "level": 2, "lane": "bridge", "status": "open", "reason": "y"},
    ]
    live = {"supremeai": {8, 9}, "supremeai-public": set()}
    new, _report = m.reconcile_entries(entries, live)
    fx = [e for e in new if e["pr"] == 9][0]
    assert fx["status"] == "needs-fix" and fx["fix_note"] == "cast bug" and fx["reason"] == "x"


def test_render_queue_text_preserves_header_and_is_valid_yaml() -> None:
    import yaml
    m = _load_module()
    original = QUEUE.read_text(encoding="utf-8")
    entries = m.load_queue()
    rendered = m.render_queue_text(original, entries)
    header = original.split("  - pr:", 1)[0]
    assert rendered.startswith(header), "হেডার/মন্তব্য byte-অক্ষত থাকতে হবে"
    doc = yaml.safe_load(rendered)
    assert [(e["repo"], e["pr"]) for e in doc["queue"]] == [(e["repo"], e["pr"]) for e in entries]


def test_rank_sync_job_auto_prs_reconciled_queue() -> None:
    raw = OPS.read_text(encoding="utf-8")
    assert "sync_pr_queue_labels.py" in raw and "pr-queue-rank-sync" in raw
    assert "config/pr_pipeline_queue.yaml" in raw, "reconcile-ফাইল টিকাতে auto-PR ধাপ থাকতে হবে"
    assert "contents: write" in raw, "push-ক্ষমতা ছাড়া reconcile-ফাইল হারিয়ে যাবে"
