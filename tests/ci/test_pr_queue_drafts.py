"""Draft PRs never hold a queue rank or become the effective Rank-1.

বাংলা: 2026-12-09 — code-coverage bot-এর WIP draft #2003 queue:rank-1 পেয়েছিল। draft merge-অযোগ্য ও
wake-পথ তাকে এড়িয়ে যায়, তাই তার নিচের সুস্থ PR (#2005) চিরকাল WAITING থাকত — গোটা কিউ থেমে যেত।
draft কিউতে থাকে (ready হলে নিজের জায়গা ফিরে পায়) কিন্তু rank/head হয় না।
"""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "sync_pr_queue_labels.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("sync_pr_queue_labels_drafts", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_draft_gets_no_rank_and_the_next_pr_moves_up():
    m = _load_module()
    entries = [{"repo": "supremeai", "pr": 3, "draft": True}, {"repo": "supremeai", "pr": 5}]
    plan = m.build_label_plan(entries, {("supremeai", 3): ["queue:rank-1"], ("supremeai", 5): ["queue:rank-2"]})
    assert plan["set"][("supremeai", 3)] == []
    assert plan["set"][("supremeai", 5)] == ["queue:rank-1"]


def test_effective_head_skips_a_draft_even_with_a_stale_rank1_label(monkeypatch):
    m = _load_module()
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: (set(), "MERGEABLE", False))
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: False)
    entries = [{"repo": "supremeai", "pr": 3, "draft": True}, {"repo": "supremeai", "pr": 5}]
    assert m.effective_head(entries, "supremeai")["pr"] == 5
    # YAML-বহির্ভূত GAP-11 fallback-ও draft-কে Rank-1 বানায় না।
    m.LIVE_DRAFTS.add(("supremeai", 3))
    assert m.effective_head([], "supremeai", {("supremeai", 3): ["queue:rank-1"]}) is None


def test_live_collection_records_drafts(monkeypatch):
    m = _load_module()
    calls = []

    def fake_gh(args):
        calls.append(args)
        return '{"number":3,"labels":[],"body":"","draft":true}\n{"number":5,"labels":[],"body":"","draft":false}\n'

    monkeypatch.setattr(m, "_gh", fake_gh)
    labels, _ = m._collect_open_prs("supremeai")
    assert set(labels) == {("supremeai", 3), ("supremeai", 5)}
    assert m.LIVE_DRAFTS == {("supremeai", 3)}
    assert "draft: .draft" in calls[0][-1]


def test_cli_a_draft_at_the_top_no_longer_stalls_the_pr_below(monkeypatch):
    m = _load_module()
    monkeypatch.setattr(m, "load_live_queue", lambda: [{"repo": "supremeai", "pr": 3}, {"repo": "supremeai", "pr": 5}])
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: (set(), "MERGEABLE", False))
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: False)

    def collect(repo):
        live = {3, 5} if repo == "supremeai" else set()
        if repo == "supremeai":
            m.LIVE_DRAFTS.add((repo, 3))
        return {(repo, pr): [] for pr in live}, {(repo, pr): "" for pr in live}

    monkeypatch.setattr(m, "_collect_open_prs", collect)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--live-queue", "--check-pr", "5", "--no-labels"])
    assert m.main() == 0  # আগে: draft #3 head → #5 WAITING (rc 1) চিরকাল
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--live-queue", "--check-pr", "3", "--no-labels"])
    assert m.main() == 1
