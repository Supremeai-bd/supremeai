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
    raw = OPS.read_text(encoding="utf-8")
    assert "sync_pr_queue_labels.py" in raw and "pr-queue-rank-sync" in raw
    assert "config/pr_pipeline_queue.yaml" in raw, "reconcile-ফাইল টিকাতে auto-PR ধাপ থাকতে হবে"
    assert "contents: write" in raw, "push-ক্ষমতা ছাড়া reconcile-ফাইল হারিয়ে যাবে"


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
        ("supremeai", 7): ["queue:hold", "queue:rank-99", "bug"]})
    assert plan["set"][("supremeai", 7)] == ["bug", "queue:hold", "queue:rank-1"]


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
        return {(repo, pr): [] for pr in live[repo]}
    monkeypatch.setattr(m, "_collect_open_pr_labels", collect)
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
    assert m.main() == 1
    assert writes and set(writes) == {"supremeai"}


def test_rank_check_precedes_expensive_jobs_and_reuses_merge_selector():
    import yaml
    jobs = yaml.safe_load(PIPELINE.read_text())["jobs"]
    preflight = jobs["resolve-execution-tier"]
    check = next(s for s in preflight["steps"] if s.get("id") == "queue-check")
    assert "--live-queue" in check["run"] and "--labels-repo" in check["run"]
    assert "--check-pr" in check["run"]
    assert "eligible=false" in check["run"]
    assert "WAITING — not verified" in check["run"]
    assert check["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert "--no-labels" in check["run"]
    for job in ("codeql", "edge-gateway-gate", "syntax-and-governance-gate", "golden-eval-harness"):
        assert "resolve-execution-tier" in jobs[job]["needs"]
    for job in ("render-heavy-gate", "render-heavy-gate-render-ci", "render-heavy-gate-fallback", "render-heavy-gate-emergency"):
        assert "resolve-execution-tier" in jobs[job]["needs"]
    landing = next(s for s in jobs["merge-verified-pr"]["steps"] if "--check-pr" in s.get("run", ""))
    assert "--live-queue" in landing["run"] and "--no-labels" in landing["run"]
    update = jobs["auto-update-open-prs"]["steps"][-1]["run"]
    assert "--next-pr" in update and "--live-queue" in update
    assert "sort_by(.number)" not in update


def test_queue_persistence_does_not_check_step_env_before_it_exists():
    import yaml
    jobs = yaml.safe_load(OPS.read_text())["jobs"]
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
    assert m.main() == 0

    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--live-queue", "--next-pr"])
    capsys.readouterr()
    assert m.main() == 0
    assert capsys.readouterr().out == "supremeai#1216\n"

    deck = m.build_flight_deck(entries, {"core/security/input_sanitizer.py"})
    assert deck[0]["ci_failed"] is True and deck[0]["overlapping_files"] == ["core/security/input_sanitizer.py"]
    assert deck[1]["ci_failed"] is False

