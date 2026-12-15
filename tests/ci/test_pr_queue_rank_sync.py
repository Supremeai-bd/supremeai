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

import pytest
from nightly_ops_support import nightly_workflow, nightly_text  # noqa: E402 — split nightly workflow loader
from queue_lock_support import active_lock

ROOT = Path(__file__).resolve().parents[2]
QUEUE = ROOT / "config" / "pr_pipeline_queue.yaml"
SCRIPT = ROOT / "scripts" / "ci" / "sync_pr_queue_labels.py"
OPS = ROOT / ".github" / "workflows" / "ops-maintenance.yml"
PIPELINE = ROOT / ".github" / "workflows" / "unified-pipeline.yml"
from workflow_split_support import unified_jobs, unified_workflow  # noqa: E402 — unified umbrella + _ci-*.yml অংশ (একই রান)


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
        ("supremeai", 9): ["queue:rank-9"],        # স্টেল rank → সরে, শুধু needs-fix (#1386)
        ("supremeai-public", 5): [],               # cross-repo, লেবেল-শূন্য
    }
    plan = m.build_label_plan(entries, pr_labels)
    # rank = যোগ্য-এন্ট্রির ঘন অবস্থান — 7→rank-1, 9→কোনো rank নয় (needs-fix), 5→rank-2 (#1386)
    assert plan["set"][("supremeai", 7)] == ["bug", "queue:rank-1"]
    assert plan["set"][("supremeai", 9)] == ["hold:needs-fix"]  # #2049: SSOT ক্যানন
    assert plan["set"][("supremeai-public", 5)] == ["queue:rank-2"]  # cross-repo
    assert "hold:needs-fix" in plan["ensure_labels"]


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


def test_peer_pair_holds_single_global_rank() -> None:
    """বাংলা (#1426): cross-repo peer-pair (একই pair-hash) = এক র‍্যাঙ্ক-ইউনিট —
    ঠিক একটি rank, canonical private-এ; mirror-কপি করা peer-এর duplicate rank
    স্ট্রিপ; পরের স্বতন্ত্র PR ঘন-পরবর্তী rank পায় (শূন্য গ্যাপ)।"""
    m = _load_module()
    pair = "93e3199e6906"
    entries = [
        {"pr": 1425, "repo": "supremeai", "status": "open"},
        {"pr": 509, "repo": "supremeai-public", "status": "open"},
        {"pr": 12, "repo": "supremeai", "status": "open"},
    ]
    pr_labels = {
        ("supremeai", 1425): ["queue:rank-2"],
        ("supremeai-public", 509): ["queue:rank-2"],  # mirror-কপি duplicate — সমস্যার প্রমাণ
        ("supremeai", 12): [],
    }
    pr_bodies = {
        ("supremeai", 1425): f"<!-- cross-repo-sync:pair={pair},src=x -->",
        ("supremeai-public", 509): f"<!-- cross-repo-sync:pair={pair},src=y -->",
        ("supremeai", 12): "plain PR body",
    }
    plan = m.build_label_plan(entries, pr_labels, pr_bodies)
    assert plan["set"][("supremeai", 1425)] == ["queue:rank-1"]
    assert plan["set"][("supremeai-public", 509)] == []  # duplicate rank সরে
    assert plan["set"][("supremeai", 12)] == ["queue:rank-2"]  # ঘন-পরবর্তী, গ্যাপ নেই


def test_pair_rank_follows_private_holder_even_when_public_first() -> None:
    """SSOT-ক্রমে public peer আগে এলেও holder = canonical private।"""
    m = _load_module()
    pair = "abcdef123456"
    entries = [
        {"pr": 509, "repo": "supremeai-public", "status": "open"},
        {"pr": 1425, "repo": "supremeai", "status": "open"},
    ]
    pr_bodies = {
        ("supremeai", 1425): f"<!-- cross-repo-sync:pair={pair} -->",
        ("supremeai-public", 509): f"<!-- cross-repo-sync:pair={pair} -->",
    }
    plan = m.build_label_plan(
        entries,
        # mirror-কপি আগেই public peer-এ rank-2 বসিয়ে রেখেছে (observed bug) —
        # এই sync-ই সেটা স্ট্রিপ করবে (শূন্য-গ্যাপ গ্লোবাল ক্রম)।
        pr_labels={("supremeai", 1425): [], ("supremeai-public", 509): ["queue:rank-2"]},
        pr_bodies=pr_bodies,
    )
    assert plan["set"][("supremeai", 1425)] == ["queue:rank-1"]
    assert plan["set"][("supremeai-public", 509)] == []  # duplicate rank সরে


def test_public_only_pr_keeps_rank_in_global_sequence() -> None:
    """public-only PR (private peer খোলা নেই) নিজেই গ্লোবাল ক্রমে rank রাখে।"""
    m = _load_module()
    pair = "deadbeef1234"
    entries = [
        {"pr": 509, "repo": "supremeai-public", "status": "open"},
        {"pr": 12, "repo": "supremeai", "status": "open"},
    ]
    pr_bodies = {
        ("supremeai-public", 509): f"<!-- cross-repo-sync:pair={pair} -->",  # peer বন্ধ
        ("supremeai", 12): "plain PR body",
    }
    plan = m.build_label_plan(
        entries,
        pr_labels={("supremeai-public", 509): [], ("supremeai", 12): []},
        pr_bodies=pr_bodies,
    )
    assert plan["set"][("supremeai-public", 509)] == ["queue:rank-1"]
    assert plan["set"][("supremeai", 12)] == ["queue:rank-2"]


def test_missing_bodies_keep_legacy_behavior() -> None:
    """pr_bodies অনুপস্থিত → প্রতিটি entry স্বতন্ত্র (আগের আচরণ অক্ষত)।"""
    m = _load_module()
    entries = [
        {"pr": 1425, "repo": "supremeai"},
        {"pr": 509, "repo": "supremeai-public"},
    ]
    plan = m.build_label_plan(
        entries,
        pr_labels={("supremeai", 1425): [], ("supremeai-public", 509): []},
        pr_bodies=None,
    )
    assert plan["set"][("supremeai", 1425)] == ["queue:rank-1"]
    assert plan["set"][("supremeai-public", 509)] == ["queue:rank-2"]


def test_sync_job_wired_in_ops_maintenance() -> None:
    raw = nightly_text()
    assert "sync_pr_queue_labels.py" in raw, "ops-maintenance-এ rank-sync জব নেই"
    assert "pr-queue-rank-sync" in raw


def test_guard_itself_is_wired_into_ci() -> None:
    raw = PIPELINE.read_text(encoding="utf-8")
    assert raw.count("tests/ci/test_pr_queue_rank_sync.py") >= 2, (
        "গার্ড-টেস্ট অবশ্যই unified-pipeline.yml-এর pytest-লিস্টে (উভয় টিয়ার) যুক্ত থাকবে"
    )

def test_reconcile_drops_stale_preserves_manual_order_appends_new_prs() -> None:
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
        ("supremeai", 1108),          # বাংলা: বিদ্যমান manual order অক্ষত
        ("supremeai", 1133),          # নতুন PR শেষে, আগের agent move বদলাবে না
        ("supremeai-public", 301),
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
    raw = nightly_text()
    assert "sync_pr_queue_labels.py" in raw and "pr-queue-rank-sync" in raw
    assert "config/pr_pipeline_queue.yaml" in raw, "reconcile-ফাইল টিকাতে auto-PR ধাপ থাকতে হবে"
    assert "contents: write" in raw, "push-ক্ষমতা ছাড়া reconcile-ফাইল হারিয়ে যাবে"


def test_find_rank_gaps_detects_empty_head_slot_and_heals_dense() -> None:
    """বাংলা: মার্জ-পরবর্তী স্টেল উইন্ডোর ফাঁকা স্লট (rank-1 শূন্য, 2..4 থাকা) শনাক্ত হবে।"""
    m = _load_module()
    stale = {
        ("supremeai", 1): ["queue:rank-2"],
        ("supremeai", 2): ["queue:rank-3"],
        ("supremeai", 3): ["queue:rank-4"],
    }
    assert m.find_rank_gaps(stale) == [1]
    dense = {("supremeai", 1): ["queue:rank-1"], ("supremeai", 2): ["queue:rank-2"]}
    assert m.find_rank_gaps(dense) == []
    assert m.find_rank_gaps({}) == []
    assert m.find_rank_gaps({("supremeai", 1): ["queue:needs-fix"]}) == []
    # মাঝামাঝি ফাঁকা স্লটও ধরা পড়বে (rank-2 শূন্য)
    mid = {("supremeai", 1): ["queue:rank-1"], ("supremeai", 3): ["queue:rank-3"]}
    assert m.find_rank_gaps(mid) == [2]


def test_sticky_live_rank_promotes_rank2_to_rank1_over_new_pr() -> None:
    """বাংলা: rank-1 ফেইল/মার্জ হলে rank-2 নিশ্চিতভাবে rank-1 হবে; নতুন unranked PR সামনে ঢুকবে না।"""
    m = _load_module()
    entries = [
        {"pr": 2153, "repo": "supremeai", "level": 2, "status": "open"},
        {"pr": 2152, "repo": "supremeai", "level": 2, "status": "open"},
        {"pr": 2151, "repo": "supremeai", "level": 2, "status": "needs-fix"},
    ]
    pr_labels = {
        ("supremeai", 2151): ["queue:rank-1", "hold:ci-failed"],
        ("supremeai", 2152): ["queue:rank-2"],
        ("supremeai", 2153): ["auto-sync"],
    }
    plan = m.build_label_plan(entries, pr_labels)
    assert "queue:rank-1" in plan["set"][("supremeai", 2152)]
    assert "queue:rank-2" in plan["set"][("supremeai", 2153)]
    assert not any(lbl.startswith("queue:rank-") for lbl in plan["set"][("supremeai", 2151)])
    # একই সাথে ডুপ্লিকেট থাকলে gap-শনাক্তকরণ অক্ষত থাকবে
    dup_and_gap = {("supremeai", 1): ["queue:rank-3"], ("supremeai", 2): ["queue:rank-3"]}
    assert m.find_rank_gaps(dup_and_gap) == [1, 2]


def test_ops_maintenance_rank_sync_runs_on_pr_lifecycle_without_auto_pr_churn() -> None:
    """বাংলা: ops-maintenance শুধু schedule/dispatch-এ চলে (প্রতি PR-এ ৫৬ skipped জব নয়); PR rank sync unified-pipeline-এ।"""
    raw = nightly_text()
    assert "pull_request:" not in raw, "ops-maintenance-এ pull_request ট্রিগার থাকা উচিত নয়"
    assert "--live-queue --consolidate" in raw, "nightly/dispatch-এ --consolidate আগের মতোই থাকতে হবে"
    # বট-কমিটে [skip ci] থাকলে মার্জ-পুশে post-merge rank sync ব্লক হয়ে যেত (#1860)।
    assert "[skip ci]" not in raw, "ops-maintenance-এর বট-কমিটে [skip ci] যেন না থাকে"


def test_manual_rerank_survives_repeated_reconcile_and_promotes_after_close():
    m = _load_module()
    entries = [
        {"repo": "supremeai", "pr": 30, "level": 3},
        {"repo": "supremeai", "pr": 10, "level": 1},
    ]
    live = {"supremeai": {10, 20, 30}, "supremeai-public": set()}
    new, _ = m.reconcile_entries(entries, live)
    assert [e["pr"] for e in new] == [30, 10, 20]
    again, report = m.reconcile_entries(new, live)
    assert again == new and not report["reordered"]
    promoted, _ = m.reconcile_entries(new, {**live, "supremeai": {10, 20}})
    assert m.queue_head(promoted)["pr"] == 10


def test_empty_queue_bootstraps_and_roundtrips():
    import yaml
    m = _load_module()
    empty = m.render_queue_text("# বাংলা: হেডার\nschema_version: 1\nqueue:\n", [])
    assert yaml.safe_load(empty)["queue"] == []
    new, _ = m.reconcile_entries([], {"supremeai": {9, 7}, "supremeai-public": {2}})
    assert [(e["repo"], e["pr"]) for e in new] == [
        ("supremeai", 7), ("supremeai", 9), ("supremeai-public", 2)]
    assert yaml.safe_load(m.render_queue_text(empty, new))["queue"] == new


def test_partial_snapshot_is_noop_even_if_missing_repo_has_no_entries():
    m = _load_module()
    entries = [{"repo": "supremeai", "pr": 7}]
    assert m.reconcile_entries(entries, {"supremeai": {7}, "supremeai-public": None})[0] == entries


def test_rank_sync_preserves_unowned_queue_safety_labels():
    m = _load_module()
    plan = m.build_label_plan([{"repo": "supremeai", "pr": 7}], {
        ("supremeai", 7): ["queue:custom", "queue:rank-99", "bug"]})
    assert plan["set"][("supremeai", 7)] == ["bug", "queue:custom", "queue:rank-1"]


def test_live_pr_collection_paginates(monkeypatch):
    m = _load_module()
    calls = []
    def fake_gh(args):
        calls.append(args)
        return '{"number":1,"labels":[]}\n{"number":101,"labels":["bug"]}\n'
    monkeypatch.setattr(m, "_gh", fake_gh)
    assert set(m._collect_open_pr_labels("supremeai")) == {("supremeai", 1), ("supremeai", 101)}
    assert "--paginate" in calls[0]


def _mock_cli(monkeypatch, entries, live, *args):
    m = _load_module()
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--live-queue", *args])
    monkeypatch.setattr(m, "load_live_queue", lambda: entries)
    def collect(repo):
        if live[repo] is None:
            raise OSError("GitHub unavailable")
        # বাংলা (#1426): seam এখন (labels, bodies) জোড়া ফেরত দেয় — body খালি
        # (pair-hash নেই) মানে প্রতিটি PR স্বতন্ত্র র‍্যাঙ্ক-ইউনিট (আগের আচরণ)।
        return {(repo, pr): [] for pr in live[repo]}, {(repo, pr): "" for pr in live[repo]}
    monkeypatch.setattr(m, "_collect_open_prs", collect)
    return m


def test_cli_rank1_passes_and_rank2_stops_before_heavy_tests(monkeypatch):
    entries = [{"repo": "supremeai", "pr": 9}, {"repo": "supremeai", "pr": 7}]
    live = {"supremeai": {7, 9}, "supremeai-public": set()}
    m = _mock_cli(monkeypatch, entries, live, "--check-pr", "9", "--no-labels")
    assert m.main() == 0
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--live-queue", "--check-pr", "7", "--no-labels"])
    assert m.main() == 1


def test_cli_cross_repo_blocked_head_cannot_be_bypassed(monkeypatch):
    entries = [{"repo": "supremeai-public", "pr": 7, "status": "blocked"},
               {"repo": "supremeai", "pr": 7}]
    live = {"supremeai": {7}, "supremeai-public": {7}}
    m = _mock_cli(monkeypatch, entries, live, "--check-pr", "7", "--no-labels")
    assert m.main() == 1
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--live-queue", "--check-pr", "7", "--repo", "supremeai-public", "--no-labels"])
    assert m.main() == 1


def test_cli_next_pr_stdout_is_machine_readable_after_stale_drop(monkeypatch, capsys):
    entries = [{"repo": "supremeai", "pr": 9}]
    m = _mock_cli(monkeypatch, entries, {"supremeai": {10}, "supremeai-public": set()}, "--next-pr")
    assert m.main() == 0
    assert capsys.readouterr().out == "supremeai#10\n"


def test_cli_unknown_snapshot_fails_closed(monkeypatch):
    m = _mock_cli(monkeypatch, [{"repo": "supremeai", "pr": 7}],
                  {"supremeai": {7}, "supremeai-public": None}, "--check-pr", "7", "--no-labels")
    assert m.main() == 1


def test_cli_labels_only_current_repo_even_when_held(monkeypatch):
    m = _mock_cli(monkeypatch, [{"repo": "supremeai-public", "pr": 7}],
                  {"supremeai": {9}, "supremeai-public": {7}},
                  "--check-pr", "9", "--labels-repo", "supremeai")
    writes = []
    monkeypatch.setattr(m, "_ensure_label", lambda repo, *a: writes.append(repo))
    monkeypatch.setattr(m, "_set_labels", lambda repo, *a: writes.append(repo))
    # বাংলা: effective head প্রতি-repo — অন্য repo-র (owner-merge) open PR এই repo-র Rank-1-কে আটকায় না;
    # শুধু `blocked` গোটা queue থামায় (test_cli_cross_repo_blocked_head_cannot_be_bypassed)।
    assert m.main() == 0
    assert writes and set(writes) == {"supremeai"}


def test_rank_check_precedes_expensive_jobs_and_reuses_merge_selector():
    jobs = unified_jobs()
    preflight = jobs["resolve-execution-tier"]
    check = next(s for s in preflight["steps"] if s.get("id") == "queue-check")
    assert "--live-queue" in check["run"] and "--labels-repo" in check["run"]
    assert "--check-pr" in check["run"]
    assert "eligible=false" in check["run"]
    assert "WAITING — not verified" in check["run"]
    assert "SELF_HEAL_PAT" in check["env"]["GH_TOKEN"]
    assert "--no-labels" in check["run"]
    for job in ("codeql", "edge-gateway-gate", "syntax-and-governance-gate"):
        assert "resolve-execution-tier" in jobs[job]["needs"]
    for job in ("render-heavy-gate", "render-heavy-gate-render-ci", "render-heavy-gate-fallback", "render-heavy-gate-emergency"):
        assert "resolve-execution-tier" in jobs[job]["needs"]
    landing = next(s for s in jobs["merge-verified-pr"]["steps"] if "--check-pr" in s.get("run", ""))
    assert "--live-queue" in landing["run"] and "--no-labels" in landing["run"]
    update = next(st["run"] for st in jobs["auto-update-open-prs"]["steps"]
                  if st.get("name") == "Update only selected Rank-1 PR branch with latest main")
    assert "--next-pr" in update and "--live-queue" in update
    assert "sort_by(.number)" not in update


def test_queue_persistence_does_not_check_step_env_before_it_exists():
    jobs = nightly_workflow()["jobs"]
    step = next(s for s in jobs["pr-queue-rank-sync"]["steps"] if s.get("name", "").startswith("Auto-PR reconciled"))
    # বাংলা: step-level GH_TOKEN step.if-এ পাওয়া যায় না; fallback github.token সবসময় দেওয়া আছে।
    assert "if" not in step
    assert "secrets.GITHUB_TOKEN" in step["env"]["GH_TOKEN"]


def test_ci_failed_rank1_does_not_block_healthy_rank2_and_flight_deck_reports_overlap(monkeypatch, capsys):
    entries = [{"repo": "supremeai", "pr": 1209}, {"repo": "supremeai", "pr": 1216}]
    live = {"supremeai": {1209, 1216}, "supremeai-public": set()}
    m = _mock_cli(monkeypatch, entries, live, "--check-pr", "1216", "--no-labels")
    meta = {
        ("supremeai", 1209): ({"core/security/input_sanitizer.py"}, "MERGEABLE", True),
        ("supremeai", 1216): ({"core/security/input_sanitizer.py"}, "MERGEABLE", False),
    }
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: meta[(repo, pr)])
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: False)  # আসল ব্যর্থতা (stale base নয়)
    assert m.main() == 0

    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--live-queue", "--next-pr"])
    capsys.readouterr()
    assert m.main() == 0
    assert capsys.readouterr().out == "supremeai#1216\n"

    deck = m.build_flight_deck(entries, {"core/security/input_sanitizer.py"})
    assert deck[0]["ci_failed"] is True and deck[0]["overlapping_files"] == ["core/security/input_sanitizer.py"]
    assert deck[1]["ci_failed"] is False


def test_rank_compaction_after_rank1_merge_never_inverts_tail_to_head() -> None:
    m = _load_module()
    # Rank 1 মার্জের পর অবশিষ্ট [rank-2, rank-3, rank-4] ক্রম ঠিক রেখে [1209, 1211, 1214] হবে (1214 কখনোই 1-এ লাফাবে না)
    surviving = [
        {"repo": "supremeai", "pr": 1209},
        {"repo": "supremeai", "pr": 1211},
        {"repo": "supremeai", "pr": 1214},
    ]
    labels = {
        ("supremeai", 1209): ["queue:rank-2"],
        ("supremeai", 1211): ["queue:rank-3"],
        ("supremeai", 1214): ["queue:rank-4"],
    }
    assert [e["pr"] for e in m.apply_manual_rank_overrides(surviving, labels)] == [1209, 1211, 1214]

    # ম্যানুয়ালি শেষের PR-কে rank-1 করলে সেটি সামনে আসবে ও বাকিরা +1 শিফট করবে
    manual = [{"repo": "supremeai", "pr": 1}, {"repo": "supremeai", "pr": 2}, {"repo": "supremeai", "pr": 3}]
    manual_labels = {
        ("supremeai", 1): ["queue:rank-1"],
        ("supremeai", 2): ["queue:rank-2"],
        ("supremeai", 3): ["queue:rank-1"],
    }
    assert [e["pr"] for e in m.apply_manual_rank_overrides(manual, manual_labels)] == [3, 1, 2]

    # নতুন খোলা লেবেলহীন PR সবসময় বিদ্যমান র‍্যাঙ্কড PR-এর পরেই থাকবে
    with_new = [{"repo": "supremeai", "pr": 1209}, {"repo": "supremeai", "pr": 1211}, {"repo": "supremeai", "pr": 1299}]
    with_new_labels = {("supremeai", 1209): ["queue:rank-2"], ("supremeai", 1211): ["queue:rank-3"], ("supremeai", 1299): []}
    assert [e["pr"] for e in m.apply_manual_rank_overrides(with_new, with_new_labels)] == [1209, 1211, 1299]

    # শুরুতে লেবেলহীন কিউতে একটিকে নির্দিষ্ট স্লটে পিন করলে সেটিই সেই স্লট পাবে
    partial = [{"repo": "supremeai", "pr": 10}, {"repo": "supremeai", "pr": 20}, {"repo": "supremeai", "pr": 30}]
    partial_labels = {("supremeai", 10): [], ("supremeai", 20): [], ("supremeai", 30): ["queue:rank-2"]}
    assert [e["pr"] for e in m.apply_manual_rank_overrides(partial, partial_labels)] == [10, 30, 20]


def test_pr_live_meta_retries_transient_unknown_mergeable(monkeypatch) -> None:
    import json
    import subprocess
    m = _load_module()
    monkeypatch.setattr(m, "_UNKNOWN_MERGEABLE_SLEEP", 0.0)
    payloads = iter([
        json.dumps({"files": [{"path": "a.py"}], "mergeable": "UNKNOWN", "statusCheckRollup": []}),
        json.dumps({"files": [{"path": "a.py"}], "mergeable": "MERGEABLE", "statusCheckRollup": []}),
    ])
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: next(payloads))
    files, mergeable, ci_failed = m._pr_live_meta("supremeai", 42)
    assert files == {"a.py"} and mergeable == "MERGEABLE" and ci_failed is False


def test_wake_waiting_reruns_skipped_verification_for_newly_eligible_pr(monkeypatch) -> None:
    import json
    import subprocess
    m = _load_module()
    entries = [{"repo": "supremeai", "pr": 1209}, {"repo": "supremeai", "pr": 1220}]
    meta = {
        ("supremeai", 1209): ({"x.py"}, "CONFLICTING", False),
        ("supremeai", 1220): ({"x.py"}, "MERGEABLE", False),
    }
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: meta[(repo, pr)])
    monkeypatch.setattr(
        subprocess, "check_output",
        lambda *a, **kw: json.dumps({
            "headRefOid": "abc1234",
            "statusCheckRollup": [
                {"name": "Tier 1: 4-Level Runner Hierarchy Preflight (<10s)", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"name": "PR Verification", "status": "COMPLETED", "conclusion": "SKIPPED"},
            ],
        }),
    )
    monkeypatch.setattr(m, "_gh", lambda args: json.dumps({"workflow_runs": [{"id": 998877, "event": "pull_request", "head_sha": "abc1234"}]}))
    reruns: list[list[str]] = []
    monkeypatch.setattr(subprocess, "check_call", lambda cmd, **kw: reruns.append(cmd) or 0)
    woken = m.wake_waiting_eligible_prs(entries, "supremeai", dry=False)
    assert woken == [1220]
    assert reruns == [["gh", "run", "rerun", "998877", "--repo", "Supremeai-bd/supremeai"]]


def test_conflict_auto_quarantines_to_needs_fix_and_auto_releases_on_fix(monkeypatch) -> None:
    m = _load_module()
    entries = [
        {"repo": "supremeai", "pr": 1209, "status": "open", "reason": "r1"},
        {"repo": "supremeai", "pr": 1211, "status": "needs-fix", "fix_note": "manual: reviewer requested change", "reason": "r2"},
        {"repo": "supremeai", "pr": 1220, "status": "open", "reason": "r3"},
    ]
    meta = {
        ("supremeai", 1209): ({"a.py"}, "CONFLICTING", False),
        ("supremeai", 1211): ({"b.py"}, "MERGEABLE", False),
        ("supremeai", 1220): ({"c.py"}, "MERGEABLE", False),
    }
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: meta[(repo, pr)])

    q1 = m.quarantine_conflicting_entries(entries)
    assert q1 == {"quarantined": ["supremeai#1209"], "released": []}
    assert entries[0]["status"] == "needs-fix"
    assert str(entries[0]["fix_note"]).startswith(m.AUTO_CONFLICT_NOTE_PREFIX)
    # ম্যানুয়াল fix_note অক্ষত থাকবে
    assert entries[1]["status"] == "needs-fix"
    assert entries[1]["fix_note"] == "manual: reviewer requested change"

    plan = m.build_label_plan(entries, {("supremeai", 1209): [], ("supremeai", 1211): [], ("supremeai", 1220): []})
    assert "hold:merge-conflict" in plan["set"][("supremeai", 1209)]
    assert "queue:needs-fix" not in plan["set"][("supremeai", 1220)]

    # কনফ্লিক্ট সমাধান হলে auto-hold স্বয়ংক্রিয়ভাবে মুক্ত হবে
    meta[("supremeai", 1209)] = ({"a.py"}, "MERGEABLE", False)
    q2 = m.quarantine_conflicting_entries(entries)
    assert q2 == {"quarantined": [], "released": ["supremeai#1209"]}
    assert entries[0]["status"] == "open" and "fix_note" not in entries[0]


def test_needs_fix_rank1_goes_on_hold_while_rank2_proceeds_continuously(monkeypatch, capsys) -> None:
    entries = [
        {"repo": "supremeai", "pr": 1209, "status": "open"},
        {"repo": "supremeai", "pr": 1223, "status": "open"},
    ]
    live = {"supremeai": {1209, 1223}, "supremeai-public": set()}
    meta = {
        ("supremeai", 1209): ({"shared.py"}, "CONFLICTING", False),
        ("supremeai", 1223): ({"shared.py"}, "MERGEABLE", False),
    }
    # ১) কনফ্লিক্টেড Rank 1 নিজে হোল্ডে যাবে (exit 1)
    m = _mock_cli(monkeypatch, [dict(e) for e in entries], live, "--check-pr", "1209", "--no-labels")
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: meta[(repo, pr)])
    assert m.main() == 1

    # ২) Rank 2 সেই হোল্ড হওয়া Rank 1-কে বাইপাস করে অনুমোদিত হবে (exit 0)
    m2 = _mock_cli(monkeypatch, [dict(e) for e in entries], live, "--check-pr", "1223", "--no-labels")
    monkeypatch.setattr(m2, "_pr_live_meta", lambda repo, pr: meta[(repo, pr)])
    assert m2.main() == 0

    # ৩) --next-pr হোল্ড হওয়া Rank 1 বাদ দিয়ে সরাসরি সুস্থ Rank 2 নির্বাচন করবে
    m3 = _mock_cli(monkeypatch, [dict(e) for e in entries], live, "--next-pr")
    monkeypatch.setattr(m3, "_pr_live_meta", lambda repo, pr: meta[(repo, pr)])
    capsys.readouterr()
    assert m3.main() == 0
    assert capsys.readouterr().out == "supremeai#1223\n"


def test_drain_follower_prs_skips_rank1_protected_and_merges_clean_verified_followers(monkeypatch) -> None:
    import json
    import subprocess
    m = _load_module()
    entries = [
        {"repo": "supremeai", "pr": 1209, "status": "needs-fix", "fix_note": m.AUTO_CONFLICT_FIX_NOTE},
        {"repo": "supremeai", "pr": 1220, "status": "open"},  # protected workflow file -> skip merge
        {"repo": "supremeai", "pr": 1223, "status": "open"},  # CLEAN + PR Verification SUCCESS -> merge!
        {"repo": "supremeai", "pr": 1225, "status": "open"},  # BEHIND + idle -> update-branch!
    ]
    meta = {
        ("supremeai", 1209): ({"x.py"}, "CONFLICTING", False),
        ("supremeai", 1220): ({".github/workflows/unified-pipeline.yml"}, "MERGEABLE", False),
        ("supremeai", 1223): ({"core/services/scraper/web_scraper.py"}, "MERGEABLE", False),
        ("supremeai", 1225): ({"scripts/agents/task_contract_schema.py"}, "MERGEABLE", False),
    }
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: meta[(repo, pr)])
    views = {
        "1220": {
            "headRefOid": "sha1220",
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "files": [{"path": ".github/workflows/unified-pipeline.yml"}],
            "statusCheckRollup": [{"name": "PR Verification", "status": "COMPLETED", "conclusion": "SUCCESS"}],
        },
        "1223": {
            "headRefOid": "sha1223",
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "files": [{"path": "core/services/scraper/web_scraper.py"}],
            "statusCheckRollup": [{"name": "PR Verification", "status": "COMPLETED", "conclusion": "SUCCESS"}],
        },
        "1225": {
            "headRefOid": "sha1225",
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "BEHIND",
            "files": [{"path": "scripts/agents/task_contract_schema.py"}],
            "statusCheckRollup": [{"name": "PR Verification", "status": "COMPLETED", "conclusion": "SUCCESS"}],
        },
    }
    monkeypatch.setattr(subprocess, "check_output", lambda cmd, **kw: json.dumps(views[cmd[3]]))
    calls: list[list[str]] = []

    def _fake_call(cmd: list[str], **kw: object) -> int:
        calls.append(cmd)
        return 0

    monkeypatch.setattr(subprocess, "call", _fake_call)
    # বাংলা (#2094 F): main-drift প্রমাণ আলাদা টেস্টে (test_follower_drain_evidence.py); এখানে বৈধ ধরা।
    monkeypatch.setattr(m, "_follower_evidence_current", lambda repo, pr, sha: (True, "tested_on_current_main"))

    res = m.drain_follower_prs(entries, "supremeai", pr_labels={}, current_pr=None, dry=False)
    # বাংলা: BEHIND follower (1225) আর update হয় না — শুধু Rank-1 update হয় (মালিকের নিয়ম)।
    assert res == {"merged": [1223], "updated": []}
    assert calls == [
        [
            "gh", "pr", "merge", "1223",
            "--repo", "Supremeai-bd/supremeai",
            "--squash", "--delete-branch",
            "--match-head-commit", "sha1223",
        ],
    ]


def test_needs_fix_never_holds_rank_slot_and_next_pr_is_promoted() -> None:
    """#1386 রিগ্রেশন: #1376 (needs-fix) rank-4 আটকে রেখেছিল, #1378 rank-5-এ আটকে ছিল।"""
    m = _load_module()
    entries = [
        {"pr": 1359, "repo": "supremeai"},
        {"pr": 1367, "repo": "supremeai"},
        {"pr": 1368, "repo": "supremeai"},
        {"pr": 1376, "repo": "supremeai", "status": "needs-fix"},
        {"pr": 1378, "repo": "supremeai"},
    ]
    pr_labels = {
        ("supremeai", 1359): ["queue:rank-1"],
        ("supremeai", 1367): ["queue:rank-2"],
        ("supremeai", 1368): ["queue:rank-3"],
        ("supremeai", 1376): ["queue:needs-fix", "queue:rank-4"],
        ("supremeai", 1378): ["queue:rank-5"],
    }
    plan = m.build_label_plan(entries, pr_labels)
    assert plan["set"][("supremeai", 1376)] == ["hold:needs-fix"]  # #2049: SSOT ক্যানন
    assert plan["set"][("supremeai", 1378)] == ["queue:rank-4"]
    assert set(plan["set"]) == {("supremeai", 1376), ("supremeai", 1378)}  # rank 1-3 অপরিবর্তিত


def test_manual_hold_label_drops_rank_without_adding_queue_status() -> None:
    m = _load_module()
    entries = [{"pr": 1, "repo": "supremeai"}, {"pr": 2, "repo": "supremeai"}]
    plan = m.build_label_plan(entries, {
        ("supremeai", 1): ["hold:needs-fix", "queue:rank-1"],
        ("supremeai", 2): ["queue:rank-2"],
    })
    assert plan["set"][("supremeai", 1)] == ["hold:needs-fix"]
    assert plan["set"][("supremeai", 2)] == ["queue:rank-1"]


def test_blocked_entry_keeps_its_rank_slot() -> None:
    m = _load_module()
    entries = [{"pr": 1, "repo": "supremeai", "status": "blocked"}, {"pr": 2, "repo": "supremeai"}]
    plan = m.build_label_plan(entries, {("supremeai", 1): [], ("supremeai", 2): []})
    assert plan["set"][("supremeai", 1)] == ["queue:blocked", "queue:rank-1"]
    assert plan["set"][("supremeai", 2)] == ["queue:rank-2"]


def test_fixed_pr_reenters_ranked_queue_with_dense_ranks() -> None:
    m = _load_module()
    entries = [
        {"pr": 10, "repo": "supremeai"},  # fix হয়েছে → status open, কিন্তু rank-লেবেল নেই
        {"pr": 11, "repo": "supremeai"},
        {"pr": 12, "repo": "supremeai"},
    ]
    pr_labels = {
        ("supremeai", 10): [],
        ("supremeai", 11): ["queue:rank-1"],
        ("supremeai", 12): ["queue:rank-2"],
    }
    ordered = m.apply_manual_rank_overrides(entries, pr_labels)
    plan = m.build_label_plan(ordered, pr_labels)
    ranks = {key: [lbl for lbl in labels if lbl.startswith("queue:rank-")]
             for key, labels in {**pr_labels, **plan["set"]}.items()}
    assert ranks[("supremeai", 10)], "fix হওয়া PR আবার rank পায়"
    assert sorted(r for v in ranks.values() for r in v) == ["queue:rank-1", "queue:rank-2", "queue:rank-3"]


# বাংলা (#1468): PR preflight-এর একক call — verdict, label sync ও follower drain একসাথে।
def test_sync_after_check_runs_drain_once_and_keeps_verdict(monkeypatch):
    entries = [{"repo": "supremeai", "pr": 9}, {"repo": "supremeai", "pr": 7}]
    live = {"supremeai": {7, 9}, "supremeai-public": set()}
    m = _mock_cli(monkeypatch, entries, live, "--check-pr", "7", "--labels-repo", "supremeai",
                  "--sync-after-check")
    monkeypatch.setattr(m, "_ensure_label", lambda *a: None)
    monkeypatch.setattr(m, "_set_labels", lambda *a: None)
    monkeypatch.setattr(m, "_disjoint_parallel_allowed", lambda *a, **k: (False, "overlap"))
    monkeypatch.delenv("PR_NUMBER", raising=False)
    drained, woken = [], []
    monkeypatch.setattr(m, "drain_follower_prs", lambda e, repo, **k: drained.append((repo, k["current_pr"])))
    monkeypatch.setattr(m, "wake_waiting_eligible_prs", lambda e, repo, dry=False, **k: woken.append(repo))
    assert m.main() == 1  # Rank 2, overlap → WAITING
    assert drained == [("supremeai", 7)] and woken == ["supremeai"]


def test_sync_after_check_unknown_evidence_is_exit_2_not_waiting(monkeypatch):
    m = _mock_cli(monkeypatch, [{"repo": "supremeai", "pr": 7}],
                  {"supremeai": {7}, "supremeai-public": None},
                  "--check-pr", "7", "--no-labels", "--sync-after-check")
    assert m.main() == 2


def test_sync_after_check_label_write_failure_is_exit_2(monkeypatch):
    import subprocess

    m = _mock_cli(monkeypatch, [{"repo": "supremeai", "pr": 7}],
                  {"supremeai": {7}, "supremeai-public": set()},
                  "--check-pr", "7", "--labels-repo", "supremeai", "--sync-after-check")
    monkeypatch.setattr(m, "_ensure_label", lambda *a: None)

    def boom(*a):
        raise subprocess.CalledProcessError(1, "gh")

    monkeypatch.setattr(m, "_set_labels", boom)
    assert m.main() == 2


def test_sync_after_check_requires_check_pr(monkeypatch):
    m = _mock_cli(monkeypatch, [], {"supremeai": set(), "supremeai-public": set()}, "--sync-after-check")
    with pytest.raises(SystemExit) as exc:
        m.main()
    assert exc.value.code == 2


def test_stale_base_guardian_failure_does_not_starve_rank1_auto_update(monkeypatch, capsys):
    """বাংলা (PR #1476 লাইভ deadlock): CI চলাকালীন main এগোলে Guardian `pr_base_changed`-এ লাল হয়;
    PR BEHIND। এটাকে ci_failed ধরলে main-push auto-update rank-1-কে বাদ দিত → কখনো update হতো না।"""
    entries = [{"repo": "supremeai", "pr": 1476}, {"repo": "supremeai", "pr": 1477}]
    live = {"supremeai": {1476, 1477}, "supremeai-public": set()}
    m = _mock_cli(monkeypatch, entries, live, "--next-pr")
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: (set(), "MERGEABLE", True))
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: pr == 1476)
    assert m.main() == 0
    assert capsys.readouterr().out == "supremeai#1476\n"


def test_stale_base_only_requires_behind_and_guardian_as_the_sole_failure(monkeypatch):
    import json as _json

    m = _load_module()

    def view(state, failing):
        rollup = [{"name": n, "status": "COMPLETED", "conclusion": "FAILURE"} for n in failing]
        rollup.append({"name": "PR Verification", "status": "COMPLETED", "conclusion": "CANCELLED"})
        payload = _json.dumps({"mergeStateStatus": state, "statusCheckRollup": rollup})
        monkeypatch.setattr(m.subprocess, "check_output", lambda *a, **k: payload)
        return m._stale_base_only("supremeai", 1)

    assert view("BEHIND", [m.GUARDIAN_CHECK]) is True
    assert view("CLEAN", [m.GUARDIAN_CHECK]) is False          # base বদলায়নি → আসল guardian block
    assert view("BEHIND", [m.GUARDIAN_CHECK, "Tier 1: Fast Safety Gate (<30s, cloud fallback)"]) is False
    monkeypatch.setattr(m.subprocess, "check_output", lambda *a, **k: (_ for _ in ()).throw(OSError("api down")))
    assert m._stale_base_only("supremeai", 1) is False          # প্রমাণ নেই → fail-closed


# ---------------------------------------------------------------------------
# বাংলা: Rank-1-only full CI — শুধু আসল Rank-1 (effective_head) heavy CI পায়; বাকিরা হালকা WAITING।
# ---------------------------------------------------------------------------
def test_only_effective_head_gets_full_ci_even_for_disjoint_rank2(monkeypatch):
    entries = [{"repo": "supremeai", "pr": 1}, {"repo": "supremeai", "pr": 2}]
    live = {"supremeai": {1, 2}, "supremeai-public": set()}
    meta = {("supremeai", 1): ({"a.py"}, "MERGEABLE", False), ("supremeai", 2): ({"b.py"}, "MERGEABLE", False)}
    m = _mock_cli(monkeypatch, entries, live, "--check-pr", "2", "--no-labels")
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: meta[(repo, pr)])
    assert m.main() == 1  # disjoint হলেও Rank-2 → WAITING (আগে disjoint lane-এ full CI পেত)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--live-queue", "--check-pr", "1", "--no-labels"])
    assert m.main() == 0


def test_effective_head_skips_holds_conflicts_red_ci_and_other_repos_but_blocked_stops(monkeypatch):
    m = _load_module()
    meta = {
        ("supremeai-public", 5): (set(), "MERGEABLE", False),
        ("supremeai", 1): (set(), "MERGEABLE", False),
        ("supremeai", 2): (set(), "CONFLICTING", False),
        ("supremeai", 3): (set(), "MERGEABLE", True),
        ("supremeai", 4): (set(), "MERGEABLE", False),
    }
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: meta[(repo, pr)])
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: False)
    entries = [{"repo": "supremeai-public", "pr": 5}] + [{"repo": "supremeai", "pr": n} for n in (1, 2, 3, 4)]
    labels = {("supremeai", 1): ["hold:owner-review"]}
    assert m.effective_head(entries, "supremeai", labels)["pr"] == 4
    # বাংলা: system-managed `queue:needs-fix` লেবেল (fix push-এর পর পুরনো) head হওয়া আটকায় না
    assert m.effective_head(entries, "supremeai", {("supremeai", 1): ["queue:needs-fix"]})["pr"] == 1
    # stale base (শুধু Guardian লাল, BEHIND) — লাল নয়
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: pr == 3)
    assert m.effective_head(entries, "supremeai", labels)["pr"] == 3
    entries.insert(0, {"repo": "supremeai-public", "pr": 9, "status": "blocked"})
    assert m.effective_head(entries, "supremeai", labels) is None


def test_red_ci_pr_is_auto_quarantined_but_stale_base_is_not(monkeypatch):
    m = _load_module()
    entries = [{"repo": "supremeai", "pr": 1, "status": "open"}, {"repo": "supremeai", "pr": 2, "status": "open"}]
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: (set(), "MERGEABLE", True))
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: pr == 2)
    assert m.quarantine_conflicting_entries(entries)["quarantined"] == ["supremeai#1"]
    assert entries[0]["status"] == "needs-fix" and entries[0]["fix_note"] == m.AUTO_CI_FIX_NOTE
    assert entries[1]["status"] == "open"


def _wake_fixture(monkeypatch, m, state, checks):
    import json
    import subprocess

    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: (set(), "MERGEABLE", False))
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: json.dumps(
        {"headRefOid": "f" * 40, "isDraft": False, "mergeStateStatus": state, "statusCheckRollup": checks}))
    monkeypatch.setattr(m, "_gh", lambda args: json.dumps({"workflow_runs": [{"id": 4242, "event": "pull_request", "head_sha": "f" * 40}]}))
    calls: list[list[str]] = []
    monkeypatch.setattr(subprocess, "check_call", lambda cmd, **kw: calls.append(cmd) or 0)
    return calls


HELD = [{"name": "PR Verification", "status": "COMPLETED", "conclusion": "SKIPPED"}]


def test_wake_updates_a_behind_head_and_reruns_a_current_one(monkeypatch):
    m = _load_module()
    entries = [{"repo": "supremeai", "pr": 7}, {"repo": "supremeai", "pr": 8}]
    calls = _wake_fixture(monkeypatch, m, "BEHIND", HELD)
    assert m.wake_waiting_eligible_prs(entries, "supremeai") == [7]
    assert calls == [["gh", "api", "-X", "PUT", "repos/Supremeai-bd/supremeai/pulls/7/update-branch",
                      "-f", "expected_head_sha=" + "f" * 40]]
    # main-push-এ BEHIND update পরের step-এর কাজ — wake কিছু করে না
    calls = _wake_fixture(monkeypatch, m, "BEHIND", HELD)
    assert m.wake_waiting_eligible_prs(entries, "supremeai", update_behind=False) == [] and calls == []
    calls = _wake_fixture(monkeypatch, m, "CLEAN", HELD)
    assert m.wake_waiting_eligible_prs(entries, "supremeai") == [7]
    assert calls == [["gh", "run", "rerun", "4242", "--repo", "Supremeai-bd/supremeai"]]


def test_wake_is_idempotent_for_running_or_already_verified_heads(monkeypatch):
    m = _load_module()
    entries = [{"repo": "supremeai", "pr": 7}]
    running = HELD + [{"name": "x", "status": "IN_PROGRESS", "conclusion": None}]
    verified = [{"name": "PR Verification", "status": "COMPLETED", "conclusion": "SUCCESS"}]
    for checks in (running, verified):
        calls = _wake_fixture(monkeypatch, m, "CLEAN", checks)
        assert m.wake_waiting_eligible_prs(entries, "supremeai") == [] and calls == []


def test_wake_dispatches_when_rank1_has_no_pr_ci_run(monkeypatch):
    """বাংলা (#2220 ধাপ ৪খ): `pull_request` trigger নেই — non-Rank-1 head আর WAITING run পায় না। Rank-1 হলে
    head-এ কোনো PR CI run না থাকলে PR-mode dispatch (live head যাচাইসহ; `pr_ci_runs.dispatch_pr_ci`)।"""
    import json, subprocess
    m = _load_module()
    entries = [{"repo": "supremeai", "pr": 7}]
    owner_only = [{"name": "Summarize Workflow Warnings", "status": "COMPLETED", "conclusion": "SUCCESS"}]
    for checks in (owner_only, []):
        monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: (set(), "MERGEABLE", False))
        monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: json.dumps({
            "headRefOid": "f" * 40,
            "isDraft": False,
            "mergeStateStatus": "CLEAN",
            "statusCheckRollup": checks,
        }))
        queries: list[list[str]] = []
        manual = {"id": 1, "event": "workflow_dispatch", "display_title": "manual", "head_sha": "f" * 40}
        monkeypatch.setattr(m, "_gh", lambda args: queries.append(args) or json.dumps({"workflow_runs": [manual]}))
        calls: list[list[str]] = []
        monkeypatch.setattr(subprocess, "check_call", lambda cmd, **kw: calls.append(cmd) or 0)
        dispatched: list[tuple] = []
        monkeypatch.setattr(m, "_owner_api", lambda: "API")
        monkeypatch.setattr(m, "dispatch_pr_ci", lambda repo, number, **kw: dispatched.append((repo, number, kw))
                            or "dispatched")
        assert m.wake_waiting_eligible_prs(entries, "supremeai") == [7]
        assert calls == [] and "event=" not in queries[0][1]
        assert dispatched == [("Supremeai-bd/supremeai", 7, {"api": "API", "expected_head": "f" * 40, "dry": False})]
        monkeypatch.setattr(m, "dispatch_pr_ci", lambda repo, number, **kw: "skip:head_moved")
        assert m.wake_waiting_eligible_prs(entries, "supremeai") == []


def test_wake_reruns_only_pr_ci_runs(monkeypatch):
    """বাংলা: query-তে event filter নেই, তাই client-side `pr_ci_runs` — হাতে-চালানো dispatch run runs[0] হলেও
    rerun হয় PR CI run (pull_request বা `PR CI #<n> · <head>` dispatch)।"""
    import json
    m = _load_module()
    calls = _wake_fixture(monkeypatch, m, "CLEAN", HELD)
    queries: list[list[str]] = []
    manual = {"id": 1, "event": "workflow_dispatch", "display_title": "manual", "head_sha": "f" * 40}
    other_pr = {"id": 2, "event": "workflow_dispatch", "display_title": "PR CI #8 · " + "f" * 40, "head_sha": "f" * 40}
    ours = {"id": 4242, "event": "workflow_dispatch", "display_title": "PR CI #7 · " + "f" * 40, "head_sha": "f" * 40}
    monkeypatch.setattr(m, "_gh", lambda args: queries.append(args)
                        or json.dumps({"workflow_runs": [manual, other_pr, ours]}))
    assert m.wake_waiting_eligible_prs([{"repo": "supremeai", "pr": 7}], "supremeai") == [7]
    runs_query = ["api", "repos/Supremeai-bd/supremeai/actions/workflows/unified-pipeline.yml/runs"
                  "?head_sha=" + "f" * 40 + "&per_page=10"]
    # বাংলা (#2220 ৪খ-ফাঁক): প্রথমে head-এর dispatch run-এর job পড়া (rollup-এ অদৃশ্য), তারপর wake-এর নিজের query
    assert queries == [runs_query, ["api", "repos/Supremeai-bd/supremeai/actions/runs/4242/jobs?per_page=100"], runs_query]
    assert calls == [["gh", "run", "rerun", "4242", "--repo", "Supremeai-bd/supremeai"]]


def test_pipeline_wires_admin_precheck_queue_advance_and_bundle():
    jobs = unified_jobs()
    steps = jobs["resolve-execution-tier"]["steps"]
    ids = [s.get("id") for s in steps]
    assert ids.index("admin-precheck") < ids.index("queue-check")
    pre = steps[ids.index("admin-precheck")]
    assert pre["env"]["GH_TOKEN"] == "${{ github.token }}" and "owner_approval.py precheck" in pre["run"]
    assert "pr_same_repo == 'true'" in pre["if"]
    check = steps[ids.index("queue-check")]
    assert check["env"]["ADMIN_HELD"] == "${{ steps.admin-precheck.outputs.held }}"
    assert check["run"].index("ADMIN_HELD") < check["run"].index("--check-pr")
    adv = jobs["queue-advance"]
    assert adv["needs"] == ["auto-update-open-prs"]
    assert adv["if"].startswith("always()") and "refs/heads/main" in adv["if"]
    assert adv["steps"][0]["with"]["ref"] == "main"  # trusted main; PR code কখনো নয়
    wake = adv["steps"][-1]
    assert "--wake-waiting" in wake["run"] and "SELF_HEAL_PAT" in wake["env"]["GH_TOKEN"]
    upd = jobs["auto-update-open-prs"]["steps"]
    assert any("owner_approval.py bundle" in s.get("run", "") for s in upd)
    # বাংলা (P5): Rank-1 update label sync-এর আগে — তাই stale `queue:rank-1` label-এ ভরসা নয়, live target।
    names = [s.get("name", "") for s in upd]
    update = upd[names.index("Update only selected Rank-1 PR branch with latest main")]
    assert "--next-pr" in update["run"] and "--live-queue" in update["run"]
    assert "--label queue:rank-1" not in update["run"]
    assert names.index("Update only selected Rank-1 PR branch with latest main") < next(
        i for i, n in enumerate(names) if n.startswith("Reconcile PR queue"))


def test_unavailable_live_state_keeps_existing_needs_fix_no_label_flapping(monkeypatch):
    """বাংলা (#1513 প্রমাণ): live state পড়া না গেলে আগের queue:needs-fix বহাল — rank ↔ needs-fix
    ওলটপালট নয়। আগে থেকে hold-মুক্ত PR অজানা অবস্থায় hold-এ যায় না (প্রমাণ ছাড়া শাস্তিও নয়)।"""
    m = _load_module()
    entries = [{"repo": "supremeai", "pr": 1, "status": "open"}, {"repo": "supremeai", "pr": 2, "status": "open"}]
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: (None, "", False))
    labels = {("supremeai", 1): ["queue:needs-fix"], ("supremeai", 2): ["queue:rank-2"]}
    q = m.quarantine_conflicting_entries(entries, None, labels)
    assert q == {"quarantined": [], "released": []}
    assert entries[0]["status"] == "needs-fix" and entries[0]["fix_note"] == m.AUTO_UNKNOWN_FIX_NOTE
    assert entries[1]["status"] == "open"
    plan = m.build_label_plan(entries, labels)
    # বাংলা (#2049): ফিল্ডে পুরনো `queue:needs-fix` থাকলে sync সেটা ক্যানন `hold:needs-fix`-এ
    # রূপান্তর করে — তথ্য অটুট, retired নামটা আর টেকে না।
    assert plan["set"].get(("supremeai", 1), ["hold:needs-fix"]) == ["hold:needs-fix"]
    assert not any(lbl.startswith("queue:rank-") for lbl in plan["set"].get(("supremeai", 1), []))
    assert m.effective_head(entries, "supremeai", labels) is entries[1]


def test_unavailable_live_state_without_labels_keeps_legacy_behaviour(monkeypatch):
    m = _load_module()
    entries = [{"repo": "supremeai", "pr": 1, "status": "open"}]
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: (None, "", False))
    m.quarantine_conflicting_entries(entries)
    assert entries[0]["status"] == "open"


def test_pr_live_meta_failure_is_reported_not_silent(monkeypatch, capsys):
    import subprocess
    m = _load_module()

    def boom(*a, **kw):
        raise subprocess.TimeoutExpired(cmd="gh", timeout=30)

    monkeypatch.setattr(subprocess, "check_output", boom)
    assert m._pr_live_meta("supremeai", 7) == (None, "", False)
    assert "live PR state" in capsys.readouterr().err


def test_main_queue_refresh_never_commits_or_pushes_to_main():
    """বাংলা: main-refresh শুধু live queue চালাবে; persistence বিদ্যমান Auto-PR lane-এ।"""

    job = unified_jobs()["auto-update-open-prs"]
    runs = "\n".join(step.get("run", "") for step in job["steps"])
    assert "git push" not in runs
    assert "git commit" not in runs
    assert 'commit -m "ci: persist reconciled PR queue' not in runs
    sync = next(i for i, step in enumerate(job["steps"])
                if step.get("uses") == "./.github/actions/sync-pr-queue")
    bundle = next(i for i, step in enumerate(job["steps"])
                  if "owner_approval.py bundle" in step.get("run", ""))
    assert sync < bundle < len(job["steps"]) - 1
    # বাংলা (P5): Rank-1 update label sync-এর আগে (দ্রুত wake); শেষ step stale-CI recovery, sync-এর পরে।
    update = next(i for i, step in enumerate(job["steps"])
                  if step.get("name") == "Update only selected Rank-1 PR branch with latest main")
    assert update < sync and "--next-pr" in job["steps"][update]["run"]
    assert "--recover-stale-ci" in job["steps"][-1]["run"]


def test_queue_persistence_stays_serialized_and_uses_authenticated_auto_pr():
    """বাংলা: queue-এর একক বিদ্যমান writer review/CI পেরোবে; credential store নয়।"""

    main = unified_jobs()["auto-update-open-prs"]
    ops = nightly_workflow()["jobs"]["pr-queue-rank-sync"]
    # বাংলা: একই serial lock (skip-safe রূপ; queue_lock_support) — cancel-in-progress নয়।
    assert active_lock("auto-update-open-prs", main) == active_lock("pr-queue-rank-sync", ops) == (
        "pr-queue-refresh", False)
    for job in (main, ops):
        checkout = next(step for step in job["steps"] if "actions/checkout@" in step.get("uses", ""))
        assert checkout["with"]["persist-credentials"] is False
    persist = next(step for step in ops["steps"] if "gh pr create" in step.get("run", ""))
    commands = persist["run"]
    assert commands.index("gh auth setup-git") < commands.index('git push origin "$BR"')
    assert commands.index('git checkout -b "$BR"') < commands.index('git push origin "$BR"')
    assert "gh pr create --base main" in commands
    assert "git push origin main" not in commands
    assert "SELF_HEAL_PAT" in persist["env"]["GH_TOKEN"]


@pytest.mark.parametrize("dirty", [False, True])
def test_existing_queue_auto_pr_shell_handles_clean_and_dirty_tree(tmp_path, dirty):
    """বাংলা: আসল maintenance shell offline stub দিয়ে চালাই; remote write কখনো নয়।"""
    import os
    import subprocess

    ops = nightly_workflow()["jobs"]["pr-queue-rank-sync"]
    script = next(step["run"] for step in ops["steps"] if "gh pr create" in step.get("run", ""))
    log = tmp_path / "calls"
    for name in ("git", "gh"):
        tool = tmp_path / name
        tool.write_text('#!/bin/sh\nprintf "%s\\n" "' + name + ' $*" >> "$CALL_LOG"\n'
                        'if [ "$1" = diff ]; then exit "$DIFF_EXIT"; fi\n')
        tool.chmod(0o755)
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"],
               CALL_LOG=str(log), DIFF_EXIT=str(int(dirty)))
    result = subprocess.run(["bash", "-euo", "pipefail", "-c", script],
                            env=env, cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    calls = log.read_text().splitlines()
    assert calls[0] == "git diff --quiet config/pr_pipeline_queue.yaml"
    if not dirty:
        assert len(calls) == 1
    else:
        assert "gh auth setup-git" in calls
        pushes = [call for call in calls if call.startswith("git push ")]
        assert len(pushes) == 1 and pushes[0].startswith("git push origin chore/pr-queue-reconcile-")
        assert any(call.startswith("gh pr create --base main --head chore/pr-queue-reconcile-")
                   for call in calls)


def test_queue_check_passes_event_action_through_env_not_shell_interpolation():
    """বাংলা: Actions context env-এ bind হয়; offline shell-ও একই trusted flow চালায়।"""

    jobs = unified_jobs()
    step = next(s for s in jobs["resolve-execution-tier"]["steps"] if s.get("id") == "queue-check")
    assert step["if"] == "steps.pr-ctx.outputs.is_pr == 'true'"
    assert step["env"]["EVENT_ACTION"] == "${{ steps.pr-ctx.outputs.pr_action }}"
    assert "${{" not in step["run"]
    assert '[ "${EVENT_ACTION:-}" = "synchronize" ] && [ "$CAN_LABEL" = true ]' in step["run"]
    # বাংলা (#2075/C1): cleanup এখন canonical script-এর flag; inline label-mutation নেই।
    cleanup = next(line for line in step["run"].splitlines() if "--clear-recovery-labels" in line)
    assert "scripts/ci/sync_pr_queue_labels.py" in cleanup
    assert '--clear-recovery-labels "$PR_NUMBER"' in cleanup
    assert "hold:owner-review" not in cleanup


@pytest.mark.parametrize("action,can_label,cleanup", [
    ("synchronize", "true", True), ("synchronize", "false", False),
    ("opened", "true", False), ('synchronize; touch injected', "true", False),
])
def test_fix_push_cleanup_shell_respects_token_boundary(tmp_path, action, can_label, cleanup):
    """বাংলা: fix push-এ system-hold মুছে; fork/read-only বা অন্য action-এ remote edit নয়।"""
    import os
    import subprocess

    jobs = unified_jobs()
    step = next(s for s in jobs["resolve-execution-tier"]["steps"] if s.get("id") == "queue-check")
    for name in ("python3", "gh"):
        tool = tmp_path / name
        tool.write_text('#!/bin/sh\nprintf "%s\\n" "' + name + ' $*" >> "$CALL_LOG"\n')
        tool.chmod(0o755)
    log = tmp_path / "calls"
    output = tmp_path / "output"
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"],
               EVENT_ACTION=action, CAN_LABEL=can_label, ADMIN_HELD="false", PR_NUMBER="7",
               GITHUB_REPOSITORY="Supremeai-bd/supremeai", GITHUB_OUTPUT=str(output),
               GITHUB_STEP_SUMMARY=str(tmp_path / "summary"), CALL_LOG=str(log))
    result = subprocess.run(["bash", "-euo", "pipefail", "-c", step["run"]],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    calls = log.read_text().splitlines()
    # বাংলা (#2075/C1): gh-তে কোনো inline label-mutation নেই; শুধু canonical script কল।
    assert not any(line.startswith("gh ") for line in calls), "inline gh হার্ড-কাট হয়নি (#2075 C1)"
    cleanup_calls = [line for line in calls if "--clear-recovery-labels" in line]
    assert len(cleanup_calls) == int(cleanup)
    if cleanup:
        assert cleanup_calls[0].startswith("python3 scripts/ci/sync_pr_queue_labels.py")
        assert "--clear-recovery-labels 7" in cleanup_calls[0], "PR number token boundary অক্ষত থাকতে হবে"
        assert "--repo supremeai" in cleanup_calls[0], "owner prefix strip (${GITHUB_REPOSITORY#*/})"
        assert "hold:owner-review" not in cleanup_calls[0]
    assert output.read_text().strip() == "eligible=true"
    assert not (ROOT / "injected").exists()


def test_rank1_completion_waker_tracks_canonical_workflow_name():
    """বাংলা: display-name literal drift হলে workflow_run কখনো wake করে না।"""
    import yaml

    pipeline = unified_workflow()
    wake = yaml.safe_load((PIPELINE.parent / "pr-queue-controller.yml").read_text())
    trigger = wake.get("on", wake.get(True))["workflow_run"]
    assert trigger["workflows"] == [pipeline["name"]]
    assert trigger["types"] == ["completed"]
    job = wake["jobs"]["wake-rank1-if-skipped"]
    assert "conclusion == 'success'" in job["if"]
    script = job["steps"][0]["run"]
    assert '"$r1_sha" = "$HEAD_SHA"' in script
    assert 'if [ "$pv_conc" != "skipped" ]' in script


def test_completion_waker_is_bounded_and_excludes_owner_hold():
    """বাংলা: success-but-skipped completion chain নিজের rerun-কে আর জাগাবে না।"""
    import yaml

    wake = yaml.safe_load((PIPELINE.parent / "pr-queue-controller.yml").read_text())
    job = wake["jobs"]["wake-rank1-if-skipped"]
    assert "github.event.workflow_run.run_attempt == 1" in job["if"]
    step = job["steps"][0]
    assert step["env"]["RUN_ATTEMPT"] == "${{ github.event.workflow_run.run_attempt }}"
    assert "hold:owner-review" in step["run"]
    assert "headRefOid,labels" in step["run"]


@pytest.mark.parametrize("live_attempt", ["1", "2", ""])
@pytest.mark.parametrize("attempt,verification,held,same_head,reruns", [
    ("1", "skipped", False, True, 1), ("2", "skipped", False, True, 0),
    ("4", "skipped", False, True, 0), ("", "skipped", False, True, 0),
    ("1", "skipped", True, True, 0), ("1", "success", False, True, 0),
    ("1", "failure", False, True, 0), ("1", "skipped", False, False, 0),
])
def test_completion_waker_shell_never_loops_or_wakes_owner_hold(tmp_path, attempt, verification, held, same_head, reruns, live_attempt):
    """বাংলা: real shell/ঘ-CLI seam fixture; network/rerun/mutation সব offline।"""
    import os
    import subprocess
    import sys
    import yaml

    job = yaml.safe_load((PIPELINE.parent / "pr-queue-controller.yml").read_text())["jobs"]["wake-rank1-if-skipped"]
    fake = tmp_path / "gh"
    fake.write_text("#!" + sys.executable + "\n" +
                    "import os, sys\n"
                    "a=sys.argv[1:]\n"
                    "if a[:1]==['api']: print(os.environ['LIVE_ATTEMPT'])\n"
                    "elif a[:2]==['run','view']: print(os.environ['PV'])\n"
                    "elif a[:2]==['pr','list']:\n"
                    "    has_filter='headRefOid,labels' in a and 'hold:owner-review' in a[a.index('--jq')+1]\n"
                    "    print('' if has_filter and os.environ['HELD']=='true' else os.environ['RANK_SHA'])\n"
                    "elif a[:2]==['run','rerun']:\n"
                    "    with open(os.environ['CALL_LOG'],'a') as f: f.write('rerun\\n')\n"
                    "else: raise SystemExit('unexpected gh call')\n")
    fake.chmod(0o755)
    log = tmp_path / "calls"
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"], RUN_ATTEMPT=attempt,
               RUN_ID="7", HEAD_SHA="a" * 40, RANK_SHA=("a" if same_head else "b") * 40,
               REPO="fixture/repo", PV=verification, HELD=str(held).lower(), CALL_LOG=str(log),
               LIVE_ATTEMPT=live_attempt)
    done = subprocess.run(["bash", "-euo", "pipefail", "-c", job["steps"][0]["run"]],
                          env=env, cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert done.returncode == 0, done.stderr
    assert (len(log.read_text().splitlines()) if log.exists() else 0) == (reruns if live_attempt == "1" else 0)


def _recovery_payload(checks=None):
    # বাংলা: queue re-entry প্রমাণ, final merge approval/quality verdict নয়।
    return {
        "headRefOid": "a" * 40, "isDraft": False, "mergeable": "MERGEABLE",
        "statusCheckRollup": checks if checks is not None else [
            {"status": "COMPLETED", "conclusion": "SUCCESS"},
            {"status": "COMPLETED", "conclusion": "SKIPPED"},
        ],
    }


@pytest.mark.parametrize("checks,expected", [
    ([], "unknown"),
    ([{"status": "COMPLETED", "conclusion": "SUCCESS"}], "ready"),
    ([{"status": "COMPLETED", "conclusion": "SKIPPED"}], "unknown"),
    ([{"status": "COMPLETED", "conclusion": "CANCELLED"}], "unknown"),
    ([{"status": "COMPLETED", "conclusion": "FAILURE"}], "failed"),
    ([{"status": "COMPLETED", "conclusion": "ACTION_REQUIRED"}], "failed"),
    ([{"status": "COMPLETED", "conclusion": "TIMED_OUT"}], "failed"),
    ([{"status": "IN_PROGRESS", "conclusion": None}], "pending"),
    ([{"status": "QUEUED", "conclusion": None}], "pending"),
    ([{"state": "SUCCESS"}], "ready"),
    ([{"state": "PENDING"}], "pending"),
    ([{"state": "ERROR"}], "failed"),
    ([{"state": "unrecognized"}], "unknown"),
    ([None], "unknown"),
    ([{"status": "COMPLETED", "conclusion": "SUCCESS"}] * 100, "unknown"),
])
def test_ci_recovery_requires_explicit_terminal_evidence(checks, expected):
    m = _load_module()
    assert m.ci_recovery_state(_recovery_payload(checks)) == expected


@pytest.mark.parametrize("field,value", [("headRefOid", ""), ("headRefOid", "not-a-sha"),
                                         ("isDraft", True), ("isDraft", None),
                                         ("mergeable", "UNKNOWN"), ("mergeable", "CONFLICTING")])
def test_ci_recovery_rejects_unready_pr_metadata(field, value):
    m = _load_module()
    payload = _recovery_payload()
    payload[field] = value
    assert m.ci_recovery_state(payload) == "unknown"


# বাংলা: #1979 queue:ci-pending লেবেল/নোট পুরোপুরি সরিয়েছে — বাকি দুই system note-ই রিকভারিতে মুক্ত হয়।
@pytest.mark.parametrize("note_name", ["AUTO_CI_FIX_NOTE", "AUTO_UNKNOWN_FIX_NOTE"])
def test_verified_ci_recovery_restores_rank_without_manual_release(monkeypatch, note_name):
    m = _load_module()
    entry = {"repo": "supremeai", "pr": 1, "status": "needs-fix", "fix_note": getattr(m, note_name)}
    monkeypatch.setattr(m, "_pr_live_meta", lambda *a: ({"a.py"}, "MERGEABLE", False))
    monkeypatch.setattr(m, "_live_ci_recovery_state", lambda *a: "ready")
    assert m.quarantine_conflicting_entries([entry])["released"] == ["supremeai#1"]
    assert entry["status"] == "open" and "fix_note" not in entry
    labels = {("supremeai", 1): ["bug", "hold:ci-failed"]}
    plan = m.build_label_plan([entry], labels)
    assert plan["set"][("supremeai", 1)] == ["bug", "queue:rank-1"]
    # বাংলা: দ্বিতীয় reconcile idempotent; release action আবার নয়।
    assert m.quarantine_conflicting_entries([entry])["released"] == []


def test_pending_and_unknown_recovery_labels_do_not_lie_about_ci_failure(monkeypatch):
    m = _load_module()
    entry = {"repo": "supremeai", "pr": 1, "status": "needs-fix", "fix_note": m.AUTO_CI_FIX_NOTE}
    monkeypatch.setattr(m, "_pr_live_meta", lambda *a: ({"a.py"}, "MERGEABLE", False))
    monkeypatch.setattr(m, "_live_ci_recovery_state", lambda *a: "pending")
    assert not m.quarantine_conflicting_entries([entry])["released"]
    # বাংলা: #1979-এর পর pending রিকভারি = CI-fix নোট/`hold:ci-failed` (আলাদা ci-pending অবস্থা নেই);
    # rank লেবেল অবশ্যই সরে — অযাচাইকৃত PR queue-তে ফেরে না।
    assert entry["fix_note"] == m.AUTO_CI_FIX_NOTE
    plan = m.build_label_plan([entry], {("supremeai", 1): ["hold:ci-failed", "queue:rank-1"]})
    assert plan["set"][("supremeai", 1)] == ["hold:ci-failed"]
    monkeypatch.setattr(m, "_live_ci_recovery_state", lambda *a: "unknown")
    m.quarantine_conflicting_entries([entry])
    assert entry["fix_note"] == m.AUTO_UNKNOWN_FIX_NOTE


def test_live_failure_or_conflict_overrides_stale_system_pending_note(monkeypatch):
    m = _load_module()
    # বাংলা: stale system note (#1979-এর পর pending নোট নেই — unknown নোটই বাকি system-অবস্থা)।
    entry = {"repo": "supremeai", "pr": 1, "status": "needs-fix", "fix_note": m.AUTO_UNKNOWN_FIX_NOTE}
    monkeypatch.setattr(m, "_pr_live_meta", lambda *a: ({"a.py"}, "MERGEABLE", True))
    monkeypatch.setattr(m, "_stale_base_only", lambda *a: False)
    m.quarantine_conflicting_entries([entry])
    assert entry["fix_note"] == m.AUTO_CI_FIX_NOTE
    monkeypatch.setattr(m, "_pr_live_meta", lambda *a: ({"a.py"}, "CONFLICTING", False))
    m.quarantine_conflicting_entries([entry])
    assert entry["fix_note"] == m.AUTO_CONFLICT_FIX_NOTE


@pytest.mark.parametrize("note", ["manual: fix requested", "owner approval required", ""])
def test_recovery_never_releases_manual_holds(monkeypatch, note):
    m = _load_module()
    entry = {"repo": "supremeai", "pr": 1, "status": "needs-fix", "fix_note": note}
    monkeypatch.setattr(m, "_pr_live_meta", lambda *a: ({"a.py"}, "MERGEABLE", False))
    def no_recovery(*args):
        pytest.fail("manual hold must not enter automated recovery")
    monkeypatch.setattr(m, "_live_ci_recovery_state", no_recovery)
    assert not m.quarantine_conflicting_entries([entry])["released"]
    assert entry["fix_note"] == note


def test_owner_approval_label_still_excludes_recovered_pr_from_rank(monkeypatch):
    m = _load_module()
    entry = {"repo": "supremeai", "pr": 1, "status": "needs-fix", "fix_note": m.AUTO_CI_FIX_NOTE}
    monkeypatch.setattr(m, "_pr_live_meta", lambda *a: ({"a.py"}, "MERGEABLE", False))
    monkeypatch.setattr(m, "_live_ci_recovery_state", lambda *a: "ready")
    m.quarantine_conflicting_entries([entry])
    plan = m.build_label_plan([entry], {("supremeai", 1): [m.NEEDS_OWNER_REVIEW_LABEL]})
    assert not any(label.startswith("queue:rank-") for label in plan["set"].get(("supremeai", 1), []))


@pytest.mark.parametrize("live_head,expected", [("a" * 40, "ready"), ("b" * 40, "unknown")])
def test_recovery_rechecks_current_head_before_release(monkeypatch, live_head, expected):
    import json
    m = _load_module()
    calls = []
    def api(args):
        calls.append(args)
        return json.dumps(_recovery_payload()) if args[0] == "pr" else live_head + "\n"
    monkeypatch.setattr(m, "_gh", api)
    assert m._live_ci_recovery_state("supremeai", 1) == expected
    # বাংলা (#2220 ৪খ-ফাঁক): মাঝে head-এর PR CI dispatch run খোঁজা (এখানে অপাঠ্য → rollup অপরিবর্তিত)
    assert len(calls) == 3
    assert calls[1][1].startswith("repos/Supremeai-bd/supremeai/actions/workflows/unified-pipeline.yml/runs?head_sha=")
    assert calls[2][:2] == ["api", "repos/Supremeai-bd/supremeai/pulls/1"]


def test_recovery_read_failure_is_unknown_not_released(monkeypatch, capsys):
    import subprocess
    m = _load_module()
    def fail(*args):
        raise subprocess.TimeoutExpired(cmd="gh", timeout=25)
    monkeypatch.setattr(m, "_gh", fail)
    assert m._live_ci_recovery_state("supremeai", 1) == "unknown"
    assert "recovery evidence unavailable" in capsys.readouterr().err


@pytest.mark.parametrize("state", ["FAILURE", "ERROR"])
def test_legacy_status_context_failure_is_not_ranked_as_healthy(monkeypatch, state):
    import json
    m = _load_module()
    monkeypatch.setattr(m.subprocess, "check_output", lambda *a, **kw: json.dumps({
        "files": [{"path": "a.py"}], "mergeable": "MERGEABLE",
        "statusCheckRollup": [{"state": state}],
    }))
    assert m._pr_live_meta("supremeai", 1) == ({"a.py"}, "MERGEABLE", True)


def test_unchanged_auto_failure_is_idempotent(monkeypatch):
    m = _load_module()
    entry = {"repo": "supremeai", "pr": 1, "status": "needs-fix", "fix_note": m.AUTO_CI_FIX_NOTE}
    monkeypatch.setattr(m, "_pr_live_meta", lambda *a: ({"a.py"}, "MERGEABLE", True))
    monkeypatch.setattr(m, "_stale_base_only", lambda *a: False)
    assert m.quarantine_conflicting_entries([entry]) == {"quarantined": [], "released": []}


@pytest.mark.parametrize("variant,refresh,reruns", [
    ("eligible", True, 0), ("rank10", True, 0), ("retry_event", False, 0), ("live_retry", False, 0),
    ("missing_live_attempt", False, 0), ("verified", False, 0), ("no_push_token", False, 0),
    ("stale_head", False, 0), ("closed", False, 0), ("fork", False, 0), ("draft", False, 0),
    ("wrong_base", False, 0), ("owner_hold", False, 0), ("manual_hold", False, 0),
    ("ci_hold", False, 0), ("no_rank", False, 0), ("rank1_label", False, 0),
    ("ambiguous_source", False, 0), ("missing_source", False, 0), ("api_failure", False, 0),
    ("invalid_head", False, 0), ("rank1_wake", False, 1),
    ("live_running", False, 0), ("live_failed", False, 0), ("live_cancelled", False, 0),
    ("live_wrong_event", False, 0), ("live_wrong_head", False, 0), ("live_unknown", False, 0),
])
def test_completed_waiting_run_refreshes_queue_only_with_current_trusted_evidence(tmp_path, variant, refresh, reruns):
    """বাংলা: আসল workflow shell ও jq selector; GitHub network/push/rerun সম্পূর্ণ fixture।"""
    import json
    import os
    import subprocess

    import yaml

    workflow = yaml.safe_load((PIPELINE.parent / "pr-queue-controller.yml").read_text())
    job = workflow["jobs"]["wake-rank1-if-skipped"]
    source = {"number": 8, "state": "open", "draft": False, "base": {"ref": "main"},
              "head": {"sha": "a" * 40, "repo": {"full_name": "fixture/repo"}},
              "labels": [{"name": "queue:rank-3"}]}
    if variant == "rank10":
        source["labels"] = [{"name": "queue:rank-10"}]
    elif variant == "stale_head":
        source["head"]["sha"] = "c" * 40
    elif variant == "closed":
        source["state"] = "closed"
    elif variant == "fork":
        source["head"]["repo"]["full_name"] = "fork/repo"
    elif variant == "draft":
        source["draft"] = True
    elif variant == "wrong_base":
        source["base"]["ref"] = "other"
    elif variant in {"owner_hold", "manual_hold", "ci_hold"}:
        source["labels"].append({"name": {"owner_hold": "hold:owner-review",
                                          "manual_hold": "hold:manual", "ci_hold": "hold:ci-failed"}[variant]})
    elif variant == "no_rank":
        source["labels"] = []
    elif variant == "rank1_label":
        source["labels"] = [{"name": "queue:rank-1"}]
    run = {"status": "completed", "conclusion": "success", "event": "pull_request", "head_sha": "a" * 40,
           "run_attempt": 2 if variant == "live_retry" else 1,
           "pull_requests": [] if variant == "missing_source" else [{"number": 8}]}
    if variant == "live_running":
        run["status"] = "in_progress"
    elif variant == "live_failed":
        run["conclusion"] = "failure"
    elif variant == "live_cancelled":
        run["conclusion"] = "cancelled"
    elif variant == "live_wrong_event":
        run["event"] = "push"
    elif variant == "live_wrong_head":
        run["head_sha"] = "b" * 40
    elif variant == "live_unknown":
        run.pop("status")
    if variant == "missing_live_attempt":
        run["run_attempt"] = None
    if variant == "ambiguous_source":
        run["pull_requests"].append({"number": 9})
    (tmp_path / "run.json").write_text(json.dumps(run))
    (tmp_path / "source.json").write_text(json.dumps(source))
    calls = tmp_path / "calls"
    fake = tmp_path / "gh"
    fake.write_text("#!" + sys.executable + "\n" +
                    "import json, os, pathlib, subprocess, sys\n"
                    "a=sys.argv[1:]\n"
                    "with open(os.environ['CALL_LOG'],'a') as f: f.write(json.dumps(a)+'\\n')\n"
                    "if a[:1]==['api']:\n"
                    "    if '/pulls/' in a[1]:\n"
                    "        if os.environ['VARIANT']=='api_failure': raise SystemExit(1)\n"
                    "        value=json.loads(pathlib.Path('source.json').read_text())\n"
                    "    else: value=json.loads(pathlib.Path('run.json').read_text())\n"
                    "elif a[:2]==['run','view']: value={'jobs':[{'name':'PR Verification','conclusion':os.environ['PV']}]}\n"
                    "elif a[:2]==['pr','list']: value=[{'headRefOid':os.environ['RANK_SHA'],'labels':[]}]\n"
                    "elif a[:2]==['run','rerun']: raise SystemExit(0)\n"
                    "else: raise SystemExit(99)\n"
                    "r=subprocess.run(['jq','-r',a[a.index('--jq')+1]],input=json.dumps(value),text=True,check=False)\n"
                    "raise SystemExit(r.returncode)\n")
    fake.chmod(0o755)
    output = tmp_path / "outputs"
    env = {**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"], "REPO": "fixture/repo",
           "RUN_ID": "7", "RUN_ATTEMPT": "2" if variant == "retry_event" else "1",
           "HEAD_SHA": "invalid" if variant == "invalid_head" else "a" * 40,
           "RANK_SHA": ("a" if variant == "rank1_wake" else "b") * 40,
           "CAN_CONSOLIDATE": "false" if variant == "no_push_token" else "true",
           "GITHUB_OUTPUT": str(output), "CALL_LOG": str(calls), "VARIANT": variant,
           "PV": "success" if variant == "verified" else "skipped"}
    done = subprocess.run(["bash", "-euo", "pipefail", "-c", job["steps"][0]["run"]], env=env,
                          cwd=tmp_path, capture_output=True, text=True, timeout=10, check=False)
    assert done.returncode == 0, done.stderr
    assert (output.read_text().strip() if output.exists() else "") == ("refresh=true" if refresh else "")
    commands = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
    assert sum(c[:2] == ["run", "rerun"] for c in commands) == reruns
    assert not any(c[:2] in (["pr", "merge"], ["pr", "close"]) for c in commands)


def test_completed_queue_refresh_reuses_trusted_engine_lock_and_bounded_landing_guards():
    import yaml

    workflow = yaml.safe_load((PIPELINE.parent / "pr-queue-controller.yml").read_text())
    unified = unified_workflow()
    ops = nightly_workflow()
    job = workflow["jobs"]["wake-rank1-if-skipped"]
    lock = active_lock("wake-rank1-if-skipped", job)
    assert lock == active_lock("auto-update-open-prs", unified["jobs"]["auto-update-open-prs"]) == ("pr-queue-refresh", False)
    assert lock == active_lock("pr-queue-rank-sync", ops["jobs"]["pr-queue-rank-sync"])
    assert "conclusion == 'success'" in job["if"] and "run_attempt == 1" in job["if"]
    assert job["permissions"] == {"contents": "read", "actions": "write", "pull-requests": "read"}
    steps = job["steps"]
    assert steps[0]["id"] == "completion"
    assert "CAN_CONSOLIDATE" in steps[0]["env"]
    for step in steps[1:]:
        assert step["if"] == "steps.completion.outputs.refresh == 'true'"
    checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"] == {"ref": "main", "persist-credentials": False}
    tick = steps[-1]
    assert "SELF_HEAL_PAT" in tick["env"]["GH_TOKEN"]
    # বাংলা: composite-এর আসল argv ও failure আলাদা offline shell fixture-এ যাচাই।
    assert tick["uses"] == "./.github/actions/sync-pr-queue"
    assert tick["with"] == {"repository": "${{ github.repository }}"}


@pytest.mark.parametrize("change,behind,expected", [
    ({}, 2, True),
    ({}, 0, False),
    ({"draft": True}, 2, False),
    ({"mergeable": None}, 2, False),
    ({"mergeable": False}, 2, False),
    ({"state": "closed"}, 2, False),
    ({"labels": [{"name": "queue:needs-fix"}]}, 2, False),
    *[({"labels": [{"name": "hold:ci-failed"}, {"name": hold}]}, 2, False)
      for hold in ["hold:owner-review", "hold:needs-fix", "hold:custom", "queue:blocked", "hold:fold-conflict"]],
    ({"base": {"ref": "release", "sha": "b" * 40}}, 2, False),
    ({"head": {"sha": "a" * 40, "repo": {"full_name": "foreign/repo"}}}, 2, False),
])
def test_stale_ci_recovery_is_not_rank_or_approval_bypass(monkeypatch, change, behind, expected):
    import json
    m = _load_module()
    pr = {"state": "open", "draft": False, "mergeable": True,
          "labels": [{"name": "hold:ci-failed"}],
          "head": {"sha": "a" * 40, "repo": {"full_name": "Supremeai-bd/supremeai"}},
          "base": {"ref": "main", "sha": "b" * 40}, **change}
    calls = []

    def gh(args):
        calls.append(args)
        if "--method" in args:
            return '{}'
        if "/issues?" in args[1]:
            return json.dumps([{"number": 1773, "pull_request": {}}])
        if "/git/ref/" in args[1]:
            return "c" * 40
        if "/compare/" in args[1]:
            assert args[1].endswith("a" * 40 + "..." + "c" * 40)
            return json.dumps({"ahead_by": behind})
        return json.dumps(pr)

    monkeypatch.setattr(m, "_gh", gh)
    assert m.recover_stale_ci("supremeai") == 0
    writes = [c for c in calls if "--method" in c]
    assert bool(writes) is expected
    if expected:
        assert writes == [["api", "--method", "PUT", "repos/Supremeai-bd/supremeai/pulls/1773/update-branch",
                           "-f", "expected_head_sha=" + "a" * 40]]
    assert not any("rerun" in c for c in calls)


@pytest.mark.parametrize("mode", ["race", "dry", "write-error"])
def test_stale_ci_recovery_race_dry_run_and_failure(monkeypatch, mode):
    import json
    import subprocess
    m = _load_module()
    reads = 0
    writes = []
    pr = {"state": "open", "draft": False, "mergeable": True,
          "labels": [{"name": "hold:ci-failed"}],
          "head": {"sha": "a" * 40, "repo": {"full_name": "Supremeai-bd/supremeai"}},
          "base": {"ref": "main", "sha": "b" * 40}}

    def gh(args):
        nonlocal reads
        if "--method" in args:
            writes.append(args)
            raise subprocess.CalledProcessError(1, "gh")
        if "/issues?" in args[1]:
            return json.dumps([{"number": 1773, "pull_request": {}}])
        if "/git/ref/" in args[1]:
            return "c" * 40
        if "/compare/" in args[1]:
            assert args[1].endswith("a" * 40 + "..." + "c" * 40)
            return '{"ahead_by": 2}'
        reads += 1
        return json.dumps({**pr, "draft": True} if reads == 2 and mode == "race" else pr)

    monkeypatch.setattr(m, "_gh", gh)
    assert m.recover_stale_ci("supremeai", dry=mode == "dry") == (1 if mode == "write-error" else 0)
    assert len(writes) == (1 if mode == "write-error" else 0)


def test_stale_ci_recovery_cli_does_not_load_or_mutate_queue(monkeypatch):
    m = _load_module()
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--recover-stale-ci", "--repo", "supremeai", "--dry-run"])
    calls = []
    monkeypatch.setattr(m, "recover_stale_ci", lambda repo, dry: calls.append((repo, dry)) or 0)

    def forbidden():
        pytest.fail("recovery must not load/rank/consolidate the queue")

    monkeypatch.setattr(m, "load_queue", forbidden)
    monkeypatch.setattr(m, "load_live_queue", forbidden)
    assert m.main() == 0
    assert calls == [("supremeai", True)]


# ── #2075/C1: push-hold মুছার একমাত্র পথ ──────────────────────────────────────

def test_push_hold_removal_lives_only_in_sync_script() -> None:
    """বাংলা (#2075/C1): unified-pipeline-এ আর কোনো inline `gh pr edit` নেই; flag script-এ আছে।"""
    pipeline = PIPELINE.read_text(encoding="utf-8")
    assert "--clear-recovery-labels" in pipeline, "workflow কলটা canonical script-এ যাওয়া বাধ্যতামূলক"
    assert "gh pr edit" not in pipeline, "inline gh pr edit হার্ড-কাট হয়নি (#2075 C1)"
    script = SCRIPT.read_text(encoding="utf-8")
    assert "--clear-recovery-labels" in script
    assert "PUSH_HOLD_LABELS" in script


def test_clear_push_holds_covers_four_axes_best_effort(monkeypatch) -> None:
    """বাংলা: চারটি axis একটাও বাদ যাবে না; একটির API ত্রুটিও exit 0 (আগের `|| true` সমতুল্য)।"""
    m = _load_module()
    calls: list[tuple[str, int, tuple[str, ...]]] = []

    def fake_remove(repo: str, pr: int, *names: str) -> list[str]:
        calls.append((repo, pr, names))
        if names and names[0] == "hold:merge-conflict":
            raise RuntimeError("simulated api failure")
        return list(names)

    monkeypatch.setattr(m, "_remove_all_variants", fake_remove)
    assert m.clear_push_holds(42, "supremeai") == 0
    assert [c[2][0] for c in calls] == list(m.PUSH_HOLD_LABELS)
    assert all(c[0] == "Supremeai-bd/supremeai" for c in calls), "owner/prefixed repo path বাধ্যতামূলক"
    # full repo path এলেও দ্বিবার prefix হবে না
    calls.clear()
    assert m.clear_push_holds(42, "Supremeai-bd/supremeai") == 0
    assert all(c[0] == "Supremeai-bd/supremeai" for c in calls)


def test_main_dispatches_clear_recovery_labels(monkeypatch) -> None:
    """বাংলা: argparse dispatch — flag দিলে queue load ছাড়াই clear_push_holds-এ যায়।"""
    m = _load_module()
    seen: dict[str, int] = {}
    monkeypatch.setattr(m, "clear_push_holds",
                        lambda pr, repo: seen.update(pr=pr) or 0)
    monkeypatch.setattr(sys, "argv",
                        ["sync", "--clear-recovery-labels", "42", "--repo", "supremeai"])
    assert m.main() == 0
    assert seen == {"pr": 42}


# ── #2089: the queue must not eat its own output ─────────────────────────────
def _load_status_labels():
    import importlib.util as _ilu
    path = ROOT / "scripts" / "ci" / "pr_github_status_labels.py"
    spec = _ilu.spec_from_file_location("pr_github_status_labels", path)
    module = _ilu.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _red(name):
    return {"name": name, "status": "COMPLETED", "conclusion": "FAILURE"}


def test_queue_meta_checks_are_not_counted_as_code_failures():
    """বাংলা: rank-preflight/PR-Verification লাল মানে "কোড ভাঙা" নয় — ওরা queue-র
    নিজের সিদ্ধান্ত জানায়। এদের লাল ধরে নিলে সব স্বাস্থ্যকর PR চিরকাল needs-fix-এ
    আটকে থাকত (queue খালি → rank-1 হওয়া যায় না → প্রিফ্লাইট exit 1 → লাল)।"""
    mod = _load_status_labels()
    only_meta = [
        _red("Tier 1: 4-Level Runner Hierarchy Preflight (<10s)"),
        _red("PR Verification"),
    ]
    any_red, real_red = mod.ci_failure_state(only_meta)
    assert any_red is True            # সত্যিই লাল — লুকিয়ে ফেলা হয়নি
    assert real_red is False          # কিন্তু কোড-ব্যর্থতা নয়


def test_real_failures_still_count_as_failures():
    """বাংলা: আসল gate লাল হলে আগের মতোই needs-fix — deadlock-fix ঢিল নয়।"""
    mod = _load_status_labels()
    mixture = [
        _red("Tier 1: Guardian review & semantic preflight"),
        _red("PR Verification"),
    ]
    any_red, real_red = mod.ci_failure_state(mixture)
    assert any_red is True
    assert real_red is True


def test_green_checks_are_neither():
    mod = _load_status_labels()
    green = [{"name": "PR Verification", "status": "COMPLETED", "conclusion": "SUCCESS"}]
    assert mod.ci_failure_state(green) == (False, False)


def test_rank_plan_excludes_non_main_base_prs() -> None:
    """base≠main PR (stacked/test-base) rank পায় না — PR-mode CI fail-closed (#2294 stall root-cause)।"""
    m = _load_module()
    entries = [
        {"pr": 7, "repo": "supremeai", "status": "open", "base": "test"},
        {"pr": 8, "repo": "supremeai", "status": "open", "base": "agent/other-branch"},  # stacked
        {"pr": 9, "repo": "supremeai", "status": "open", "base": "main"},
    ]
    pr_labels = {
        ("supremeai", 7): ["queue:rank-1"],  # স্টেল rank → সরে (base=test)
        ("supremeai", 8): [],
        ("supremeai", 9): [],
    }
    plan = m.build_label_plan(entries, pr_labels)
    assert plan["set"][("supremeai", 7)] == []           # rank সরে, নতুন কিছু নয়
    assert plan["set"].get(("supremeai", 8), []) == []   # stacked → rank নয় (অপরিবর্তিত হলে plan-এ নেই)
    assert plan["set"][("supremeai", 9)] == ["queue:rank-1"]  # ঘন গণনা: main-base-ই পায়


def test_rank_plan_recheck_promotion_skips_non_main_base() -> None:
    """recheck-প্রোমোশনও base≠main PR-কে rank-1 দেবে না (queue শূন্য থাকলেও)।"""
    m = _load_module()
    entries = [{"pr": 7, "repo": "supremeai", "status": "open", "base": "test"}]
    pr_labels = {("supremeai", 7): []}
    pr_states = {("supremeai", 7): {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN"}}
    plan = m.build_label_plan(entries, pr_labels, pr_states=pr_states)
    ranked = [lbl for lbl in plan["set"].get(("supremeai", 7), []) if lbl.startswith("queue:rank-")]
    assert not ranked


def test_queue_heads_skip_non_main_base() -> None:
    """effective_head/_queue_heads base≠main PR বাদ দেয় — dispatch gate পরিষ্কার (#2294)।"""
    m = _load_module()
    entries = [
        {"pr": 7, "repo": "supremeai", "status": "open", "base": "test"},
        {"pr": 8, "repo": "supremeai", "status": "open", "base": "main"},
    ]
    meta_cache = {
        ("supremeai", 7): (None, "MERGEABLE", False),
        ("supremeai", 8): (None, "MERGEABLE", False),
    }
    head = m.effective_head(entries, "supremeai", pr_labels=None, meta_cache=meta_cache)
    assert head and head["pr"] == 8
