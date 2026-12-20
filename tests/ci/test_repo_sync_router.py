"""Unit tests for diff-gated 4-zone repo sync router (#2555)."""

from __future__ import annotations

from scripts.ci.repo_sync_router import load_sync_manifest, plan_diff_sync


def test_private_core_only_change_is_noop():
    plan = plan_diff_sync(
        ["core/api/routes/chat.py", "gateway/service/app.py"],
        repo_side="private",
    )
    assert not plan.should_run
    assert not plan.trigger_two_way
    assert not plan.trigger_one_way_evict


def test_private_public_mirror_change_triggers_two_way():
    plan = plan_diff_sync(
        ["public-mirror/src/App.tsx", "core/main.py"],
        repo_side="private",
    )
    assert plan.should_run
    assert plan.trigger_two_way
    assert not plan.trigger_one_way_evict
    assert plan.two_way_paths == ("public-mirror/src/App.tsx",)


def test_public_two_way_change_triggers_two_way():
    plan = plan_diff_sync(
        ["src/components/ChatThread.tsx", "vite.config.ts"],
        repo_side="public",
    )
    assert plan.should_run
    assert plan.trigger_two_way
    assert not plan.trigger_one_way_evict
    assert plan.two_way_paths == ("src/components/ChatThread.tsx", "vite.config.ts")


def test_public_only_and_ignore_both_are_noop():
    plan = plan_diff_sync(
        [
            ".github/workflows/ci.yml",
            "package-lock.json",
            "knowledge-share/note.md",
            "node_modules/foo/index.js",
            "graphify-out/graph.json",
        ],
        repo_side="public",
    )
    assert not plan.should_run
    assert not plan.trigger_two_way
    assert not plan.trigger_one_way_evict


def test_public_private_only_leak_triggers_one_way_eviction():
    plan = plan_diff_sync(
        ["core/secret_logic.py", "gateway/admin_auth.py"],
        repo_side="public",
    )
    assert plan.should_run
    assert not plan.trigger_two_way
    assert plan.trigger_one_way_evict
    assert plan.evict_to_private_paths == ("core/secret_logic.py", "gateway/admin_auth.py")


def test_manifest_schema_valid():
    manifest = load_sync_manifest()
    assert manifest["schema"] == "repo-sync-manifest/1"
    assert manifest["loop_protection"]["skip_tag"] == "[skip-mirror-sync]"
