"""The merge gate's protected-path classifier (tiny_brain_pr_guard.py).

This is the function that decides whether a PR needs a human: if it silently
stops recognising a protected prefix, PRs touching the gateway, the auth routes
or the constitution start self-merging. The paths below include the ones added
on 2026-11-19 (provider core) — a regression there would be a live-customer
blast radius, so each is pinned by name.
"""

from __future__ import annotations

import sys

import pytest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))

import tiny_brain_pr_guard as guard  # noqa: E402


def test_admin_critical_paths_require_a_human():
    """বাংলা (#1420): শুধু gate / secret / data / deploy path-এ path দেখেই admin।"""
    for path, category in (
        ("scripts/ci/tiny_brain_pr_guard.py", "gate"),
        ("config/owner_approvers.json", "gate"),
        (".github/workflows/pr-queue-controller.yml", "gate"),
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
        # বাংলা: .github/scripts/constitution/ ও Tower tools/ আর রুটিন নয় — `agent` শ্রেণি (মালিকের নিয়ম, ২০২৬-১২-০৩)
        "gateway/provider_chain.py",
        "gateway/main.py",
        "infrastructure/mcp-control-plane/src/health/x.ts",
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
        # বাংলা: scripts/ci/sarif_permission_guard.py pre-push roster-এ চলে → এখন `agent` (admin)
        "scripts/ci/sync_pr_queue_labels.py",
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
        # বাংলা: http_server.ts থেকে সরানো admin route-গুলোও একই রিভিউ পায়।
        "infrastructure/mcp-control-plane/src/http/client_routes.ts",
        "infrastructure/mcp-control-plane/src/http/admin_routes.ts",
        "infrastructure/mcp-control-plane/src/http/common.ts",
    ):
        assert guard.is_protected_path(path), f"{path} must need review"


RULES = ".github/constitution/rules.yml"


def reasons(patch, path=RULES, **extra):
    def no_api(endpoint):
        raise AssertionError(f"বাংলা: reason classification-এ network নিষিদ্ধ: {endpoint}")

    return guard.admin_reasons(
        [{"filename": path, "patch": patch, **extra}],
        repo=guard.REPO, head_sha="a" * 40, api=no_api,
    )


@pytest.mark.parametrize("patch", [
    '@@ -1 +1 @@\n-  rules_version: "3.4"\n+  rules_version: "3.5"',
    '@@ -1 +1,2 @@\n-  rules_version: "3.4"\n+  rules_version: "3.5"\n+  found_problem_fix_or_file: true',
    '@@ -1,2 +1,2 @@\n-  severity: WARN\n-  fixable: false\n+  severity: BLOCK\n+  fixable: true',
    '@@ -1 +1 @@\n-  enabled: true # পুরনো\n+  enabled: false # নতুন',
])
def test_yaml_modification_still_requires_owner_with_honest_reason(patch):
    # বাংলা: rules.yml এখন সবসময় `agent` (agent-নিয়মের SSOT); বিষয়বস্তুর সৎ কারণও সাথে থাকে।
    assert reasons(patch) == [f"{RULES}: agent", f"{RULES}: gate_rules_modified"]


@pytest.mark.parametrize("patch", [
    None,
    '@@ -1 +0,0 @@\n-  rule_001: true',
    '@@ -1 +1 @@\n-  rule_001: true\n+  rule_002: true',
    '@@ -1,2 +1 @@\n-  rule_001: true\n-  rule_002: true\n+  rule_001: false',
    '@@ -1 +1 @@\n-  rule_001: true\n+    rule_001: false',
    # বাংলা: অন্য parent-এর একই leaf key মুছে যাওয়া key-কে ঢাকবে না।
    '@@ -1,4 +1,4 @@\n first:\n-  enabled: true\n second:\n+  enabled: false',
    '@@ -1 +1 @@\n-  enabled: true\n@@ -10 +10 @@\n+  enabled: false',
    # বাংলা: duplicate key-র multiplicity হারালে conservative removal।
    '@@ -1,2 +1 @@\n-  enabled: true\n-  enabled: false\n+  enabled: true',
    '@@ -1 +1 @@\n-  [one, two]\n+  [one, three]',
])
def test_deletions_and_unknown_changes_remain_fail_closed(patch):
    assert reasons(patch) == [f"{RULES}: agent", f"{RULES}: gate_rules_removed"]


@pytest.mark.parametrize("patch", [
    "@@ -1 +1,2 @@\n existing: true\n+new_rule: true",
    "@@ -1 +1 @@\n-# পুরনো মন্তব্য\n+# নতুন মন্তব্য",
    "@@ -1 +1 @@\n-\n+ ",
    "--- a/.github/constitution/rules.yml\n+++ b/.github/constitution/rules.yml",
    "",
])
def test_pure_additions_and_comments_still_need_owner_as_agent_rules(patch):
    # বাংলা (মালিকের নিয়ম, ২০২৬-১২-০৩): agent-নিয়মে যোগ করাও admin — শুধু `agent` কারণ, content-কারণ নয়।
    assert reasons(patch) == [f"{RULES}: agent"]


@pytest.mark.parametrize("patch", [None, "@@ -1 +1 @@\n-old_test.py\n+new_test.py"])
def test_battery_manifest_is_not_reinterpreted_as_yaml(patch):
    path = "config/ci/pr-battery.args"
    assert reasons(patch, path) == [f"{path}: gate_rules_removed"]


def test_renamed_rules_file_keeps_review():
    assert reasons(
        "@@ -1 +1 @@\n-  enabled: true\n+  enabled: false",
        "config/renamed.yml", previous_filename=RULES, status="renamed",
    ) == [f"{RULES}: agent", "config/renamed.yml: gate_rules_modified"]


def test_guards_that_hooks_run_need_a_human():
    """বাংলা: pre-push roster-এর guard বদলানো = প্রতিটি dev মেশিনে চলা কোড বদলানো → admin।"""
    assert guard.admin_path_reason("scripts/ci/sarif_permission_guard.py") == "agent"
    assert guard.admin_path_reason("infrastructure/mcp-control-plane/src/tools/x.ts") == "agent"
