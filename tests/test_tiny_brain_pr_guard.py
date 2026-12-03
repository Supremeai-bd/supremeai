"""The merge gate's protected-path classifier (tiny_brain_pr_guard.py).

This is the function that decides whether a PR needs a human: if it silently
stops recognising a protected prefix, PRs touching the gateway, the auth routes
or the constitution start self-merging. The paths below include the ones added
on 2026-11-19 (provider core) — a regression there would be a live-customer
blast radius, so each is pinned by name.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))

import tiny_brain_pr_guard as guard  # noqa: E402


def test_admin_critical_paths_require_a_human():
    """বাংলা (#1420): শুধু gate / secret / data / deploy path-এ path দেখেই admin।"""
    for path, category in (
        ("scripts/ci/tiny_brain_pr_guard.py", "gate"),
        ("config/owner_approvers.json", "gate"),
        (".github/workflows/owner-approval.yml", "gate"),
        ("core/security/vault.py", "secret"),
        ("gateway/service/keygen.py", "secret"),
        ("core/alembic_migrations/versions/x.py", "data"),
        ("render.yaml", "deploy"),
        (".github/workflows/deploy-rollback.yml", "deploy"),
    ):
        assert guard.admin_path_reason(path) == category, path
        assert guard.is_protected_path(path), f"{path} must need review"


def test_routine_surfaces_no_longer_need_a_human():
    """বাংলা: CI ছোঁয়া, provider core, tests — CI সবুজ হলে auto-merge (owner নির্দেশ)।"""
    for path in (
        ".github/workflows/unified-pipeline.yml",  # বিষয়বস্তু দেখে, path দেখে নয়
        ".github/scripts/constitution/gates.py",
        "gateway/provider_chain.py",
        "gateway/main.py",
        "infrastructure/mcp-control-plane/src/tools/x.ts",
        "scripts/ci/sync_pr_queue_labels.py",
        "tests/test_tiny_brain_guard.py",
        ".env.example",
    ):
        assert guard.admin_path_reason(path) is None, path


def test_secret_files_are_protected_by_suffix():
    assert guard.is_protected_path("deploy/.env.production")
    assert guard.is_protected_path(".env")
    assert not guard.is_protected_path("docs/ENVIRONMENT_SECRETS_RUNBOOK.md")


def test_ordinary_paths_are_not_protected():
    for path in (
        "docs/README.md",
        "scripts/ci/sarif_permission_guard.py",
        "tests/test_sarif_permission_guard.py",
    ):
        assert not guard.is_protected_path(path), f"{path} must not need review"


def test_match_is_case_insensitive():
    assert guard.is_protected_path("SCRIPTS/CI/TINY_BRAIN_PR_GUARD.PY")


def test_classify_tier_is_a_path_only_preview():
    tier, paths = guard.classify_tier({"render.yaml", "docs/README.md"})
    assert (tier, paths) == ("red", ["render.yaml"])
    assert guard.classify_tier({".github/workflows/unified-pipeline.yml", "core/api/routes/items.py"}) == ("green", [])


def test_tower_session_auth_is_protected():
    """বাংলা মন্তব্য: Tower-এর session auth fail-open হলে anonymous admin পায় — মানুষ লাগবে।"""
    for path in (
        "infrastructure/mcp-control-plane/src/http_server.ts",
        "infrastructure/mcp-control-plane/src/lib/session_principal.ts",
    ):
        assert guard.is_protected_path(path), f"{path} must need review"
