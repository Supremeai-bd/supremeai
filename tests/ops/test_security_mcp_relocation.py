"""Contract checks for #2297 R3 Batch 3 relocation into ``core.security`` and ``core.mcp_runtime``."""
# বাংলা মন্তব্য (#2297 R3-3a): ৪টি security মডিউলের canonical অবস্থান,
# thin sys.modules alias identity, এবং deferred ৪টি bootstrap/stub মডিউল অক্ষত থাকার যাচাই।
from __future__ import annotations

import importlib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

BATCH_3_EXPORTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("api_key_vault", "core.security", ("ApiKeyVault", "get_vault", "resolve_provider_key")),
    (
        "ast_security_scanner",
        "core.security",
        ("ASTSecurityScanner", "ASTSecurityScannerEngine", "ImmuneSystemScanner", "SecuritySandboxError"),
    ),
    ("ip_blocklist_manager", "core.security", ("IPBlocklistManager", "RulesMutator")),
    ("upload_validator", "core.security", ("MAX_UPLOAD_BYTES", "validate_upload")),
    ("mcp_allowlist", "core.mcp_runtime", ("MCPAllowlist", "get_mcp_servers")),
    ("mcp_audit", "core.mcp_runtime", ("MCPAuditEntry", "audit_tool_call", "get_audit_logger")),
    ("mcp_client", "core.mcp_runtime", ("MCPRegistryClient", "ControlTowerClient", "control_tower")),
    ("mcp_policy", "core.mcp_runtime", ("PolicyEngine", "RiskEngine", "TOOL_PROVIDER_ACTION", "evaluate_tool", "get_policy_engine")),
    ("mcp_policy_schema_generated", "core.mcp_runtime", ("PROVIDER_RULES", "SCHEMA_HASH", "SCHEMA_VERSION", "TOOL_PROVIDER_ACTION")),
)

# #2567: core/ → apps/core/ — canonical অবস্থানও নতুন layout-এ।
DEFERRED_ROOT_MODULES: tuple[str, ...] = (
    "apps/core/secret_utils.py",
    "apps/core/secret_policy.py",
    "apps/core/url_policy.py",
    "apps/core/firebase_auth.py",
)


@pytest.mark.parametrize("stem,pkg,exports", BATCH_3_EXPORTS)
def test_batch_3_alias_resolves_to_canonical_module(stem, pkg, exports):
    target = importlib.import_module(f"{pkg}.{stem}")
    try:
        shim = importlib.import_module(f"core.{stem}")
    except ModuleNotFoundError:
        # #2567 রি-স্ট্রাকচার: legacy root-level sys.modules shim সরানো হয়েছে
        # (main-এও নেই) — canonical path + exports যাচাই চলতে থাকে।
        shim = None
    if shim is not None:
        assert shim is target
    # #2567: core.* package এখন apps/core/ থেকে আসে (PYTHONPATH=apps/core)।
    expected = REPO_ROOT.joinpath("apps", *pkg.split("."), f"{stem}.py").resolve()
    assert Path(target.__file__).resolve() == expected
    missing = [name for name in exports if not hasattr(target, name)]
    assert not missing, f"{pkg}.{stem} missing exports: {missing}"


def test_legacy_security_facades_reexport_canonical_classes():
    from core.immune_system import ImmuneSystemScanner as LegacyScanner
    from core.rules_mutator import RulesMutator as LegacyMutator
    from core.security.ast_security_scanner import ImmuneSystemScanner
    from core.security.ip_blocklist_manager import RulesMutator

    assert LegacyScanner is ImmuneSystemScanner
    assert LegacyMutator is RulesMutator


def test_deferred_bootstrap_and_stub_modules_remain_at_core_root():
    # বাংলা মন্তব্য: core.security.__init__-এর eager fastapi/config import-এর কারণে
    # ৩টি stdlib-only primitive এবং ০-caller firebase_auth stub ইচ্ছাকৃতভাবে রুটে রাখা আছে।
    for rel in DEFERRED_ROOT_MODULES:
        assert (REPO_ROOT / rel).is_file(), rel
    # core/Dockerfile sets WORKDIR=/app to core/; core/mcp/ would shadow PyPI mcp==1.30.0.
    assert not (REPO_ROOT / "apps" / "core" / "mcp").exists()


def test_mcp_policy_uses_generated_tool_map_and_evaluates():
    from core.mcp_runtime.mcp_policy import TOOL_PROVIDER_ACTION, evaluate_tool
    from core.mcp_runtime.mcp_policy_schema_generated import TOOL_PROVIDER_ACTION as GEN_MAP

    assert TOOL_PROVIDER_ACTION == GEN_MAP
    assert len(TOOL_PROVIDER_ACTION) > 0
    decision, risk = evaluate_tool("read_graph")
    assert (decision, risk) == ("ALLOW", "R0")
    exec_decision, exec_risk = evaluate_tool("execute_python_code")
    assert (exec_decision, exec_risk) == ("REQUIRE_APPROVAL", "R5")
