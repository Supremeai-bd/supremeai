"""Unit tests for diff-gated 4-zone repo sync router (#2555)."""

from __future__ import annotations

from ops.ci.repo_sync_router import (
    DEFAULT_MANIFEST,
    _parse_simple_manifest_fallback,
    load_sync_manifest,
    main,
    plan_diff_sync,
)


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
        ["public-mirror/functions/api.ts", "core/main.py"],
        repo_side="private",
    )
    assert plan.should_run
    assert plan.trigger_two_way
    assert not plan.trigger_one_way_evict
    assert plan.two_way_paths == ("public-mirror/functions/api.ts",)


def test_public_two_way_change_triggers_two_way():
    plan = plan_diff_sync(
        ["functions/components/ChatThread.tsx", "vite.config.ts"],
        repo_side="public",
    )
    assert plan.should_run
    assert plan.trigger_two_way
    assert not plan.trigger_one_way_evict
    assert plan.two_way_paths == ("functions/components/ChatThread.tsx", "vite.config.ts")


def test_dotfile_two_way_membership_survives_normalization():
    """Public #1149 parity: `.prettierrc.json` must stay a two_way member.

    The old `lstrip("./")` ate the leading dot (`.prettierrc.json` →
    `prettierrc.json`), so changes to manifest-declared dotfiles never
    triggered two-way sync.
    """
    plan = plan_diff_sync([".prettierrc.json"], repo_side="public")
    assert plan.trigger_two_way, "manifest two_way dotfile must trigger"
    assert plan.two_way_paths == (".prettierrc.json",)
    # `./` prefix still strips (the only thing _norm_rel removes)
    plan2 = plan_diff_sync(["./vite.config.ts"], repo_side="public")
    assert plan2.two_way_paths == ("vite.config.ts",)


def test_twin_and_patch_dirs_are_never_evicted():
    """B1 (#1142): public ops/ci + .patches are unsynced — eviction would undo B1."""
    plan = plan_diff_sync(
        [
            "ops/ci/repo_sync_router.py",
            "ops/ci/check_root_config_drift.py",
            ".patches/private/deferred/voice-intelligence-layer.patch",
            "core/secret_logic.py",  # still a real private_only leak
        ],
        repo_side="public",
    )
    evict = set(plan.evict_to_private_paths)
    assert "ops/ci/repo_sync_router.py" not in evict
    assert "ops/ci/check_root_config_drift.py" not in evict
    assert ".patches/private/deferred/voice-intelligence-layer.patch" not in evict
    assert evict == {"core/secret_logic.py"}
    assert plan.trigger_one_way_evict  # the real leak still triggers


def test_unsynced_paths_never_trigger_sync():
    """Phase 2/3 (#2371): `unsynced` = engine never syncs — no trigger, no evict."""
    for side, paths in (
        # README.md, AGENTS.md and app trees (src, src-tauri, e2e, public) are two_way;
        # only unsynced roots/dirs like ops/ci, .patches, LICENSE must be a no-op.
        ("public", ["ops/ci/foo.py", ".patches/private/x.patch", "LICENSE"]),
        ("private", ["public-mirror/LICENSE"]),
    ):
        plan = plan_diff_sync(paths, repo_side=side)
        assert not plan.should_run, f"{side} {paths} must be a no-op (unsynced)"
        assert not plan.trigger_two_way and not plan.trigger_one_way_evict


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


def test_cli_github_output_private_and_public(tmp_path):
    out_priv = tmp_path / "priv.out"
    rc = main(["--repo-side", "private", "--github-output", str(out_priv), "--files", "public-mirror/functions/api.ts"])
    assert rc == 0
    text_priv = out_priv.read_text(encoding="utf-8")
    assert "direction=push" in text_priv
    assert "trigger_two_way=true" in text_priv

    out_noop = tmp_path / "noop.out"
    rc = main(["--repo-side", "private", "--github-output", str(out_noop), "--files", "core/main.py"])
    assert rc == 0
    assert "direction=\n" in out_noop.read_text(encoding="utf-8")

    out_pub = tmp_path / "pub.out"
    rc = main(["--repo-side", "public", "--github-output", str(out_pub), "--files", "core/leak.py"])
    assert rc == 0
    text_pub = out_pub.read_text(encoding="utf-8")
    assert "direction=pull" in text_pub
    assert "trigger_one_way_evict=true" in text_pub
    assert "evict_paths=core/leak.py" in text_pub


def test_stdlib_fallback_parser_matches_manifest():
    fallback = _parse_simple_manifest_fallback(DEFAULT_MANIFEST.read_text(encoding="utf-8"))
    assert fallback["schema"] == "repo-sync-manifest/1"
    assert fallback["two_way"]["dirs"] == [
        "functions", "packages", "docs", "examples", "src", "src-tauri", "e2e", "public"
    ]
    assert "README.md" in fallback["two_way"]["files"]
    assert "AGENTS.md" in fallback["two_way"]["files"]
    assert "ops/ci" in fallback["unsynced"]["dirs"]
    assert "LICENSE" in fallback["unsynced"]["files"]
    assert "core/**" in fallback["private_only"]
