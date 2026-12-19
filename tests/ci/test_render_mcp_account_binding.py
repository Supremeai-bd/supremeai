"""#1506 A3: every Render account map must bind ``mcp`` to the registry account.

বাংলা: config/service_registry.yaml বলে mcp = `supremeai-mcp-tower-live`,
key = RENDER_API_PAYKARI (alias RENDER_API_KEY_PAYKARI), ID = RENDER_MCP_SERVICE_ID।
অথচ quota/budget/preflight স্ক্রিপ্টগুলো retired RENDER_API_KEY_4 / RENDER_MCP_SVC_ID
পড়ত — ফলে mcp-এর build-minute/quota ভুল (retired) অ্যাকাউন্টে মাপা হতো। এই টেস্ট
registry-কে SSOT ধরে ড্রিফট আবার ঢোকা আটকায়।
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = yaml.safe_load((ROOT / "config/service_registry.yaml").read_text(encoding="utf-8"))
MCP = REGISTRY["services"]["mcp"]
MCP_KEYS = {MCP["canonical_api_key_env"], *MCP.get("api_key_aliases", [])}
RETIRED = ("RENDER_API_KEY_4", "RENDER_MCP_SVC_ID", "srv-dbv1u0ou01pc73cil0tg")

# Files that carry a hard-coded Render account map (wired or operator-run).
ACCOUNT_MAP_FILES = (
    "core/services/render_account_service.py",
    "scripts/ci/render_build_quota_guard.py",
    "scripts/ci/render_build_budget_guard.py",
    "scripts/ci/deploy_doctor.py",
    "scripts/ci/deploy_preflight_guard.py",
    "scripts/ops/update_cors_hosts.py",
    ".github/scripts/platform_agent_check.py",
    ".github/scripts/platform_deep_audit.py",
)


def test_registry_mcp_binding_is_paykari() -> None:
    assert MCP["render_name"] == "supremeai-mcp-tower-live"
    assert MCP["canonical_api_key_env"] == "RENDER_API_PAYKARI"
    assert MCP["canonical_service_id_env"] == "RENDER_MCP_SERVICE_ID"


@pytest.mark.parametrize("rel", ACCOUNT_MAP_FILES)
def test_no_retired_mcp_account_names(rel: str) -> None:
    lines = []
    for line in (ROOT / rel).read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        # Allow the explicit Blue-Green standby slot (`tower-backup`) to reference RENDER_API_KEY_4.
        if '"tower-backup"' in line and "RENDER_MCP_BACKUP_SERVICE_ID" in line:
            continue
        lines.append(line)
    code = "\n".join(lines)
    hits = [name for name in RETIRED if re.search(rf"(?<![A-Z0-9_]){re.escape(name)}(?![A-Z0-9_])", code)]
    assert not hits, f"{rel} still binds mcp to retired account/service: {hits}"


def _load(rel: str):
    spec = importlib.util.spec_from_file_location(Path(rel).stem, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_quota_guard_mcp_uses_registry_account() -> None:
    guard = _load("scripts/ci/render_build_quota_guard.py")
    # বাংলা মন্তব্য (#1534): guard এখন SSOT রেজলভার ব্যবহার করে — হার্ডকোড কি-ম্যাপ নয়।
    # চুক্তি অপরিবর্তিত: mcp সার্ভিস registry-রোল থেকে Paykari কি পায়; alias কেবল
    # canonical অনুপস্থিত হলে; অন্য অ্যাকাউন্টের কি কখনো নয়।
    assert guard.SERVICE_ROLE_MAP[MCP["render_name"]] == "mcp"
    rsk = _load("scripts/ci/render_service_keys.py")
    assert rsk.resolve_api_key_env({"RENDER_API_KEY_PAYKARI": "alias"}, "mcp") == "RENDER_API_KEY_PAYKARI"
    assert rsk.resolve_api_key({"RENDER_API_PAYKARI": "canon", "RENDER_API_KEY_PAYKARI": "alias"}, "mcp") == "canon"
    assert rsk.resolve_api_key({"RENDER_API_KEY": "core", "RENDER_API_KEY_4": "retired"}, "mcp") is None


def test_budget_guard_mcp_entry_matches_registry() -> None:
    guard = _load("scripts/ci/render_build_budget_guard.py")
    entry = next(s for s in guard.SERVICES if s["role"] == "mcp")
    assert entry["name"] == MCP["render_name"]
    # বাংলা মন্তব্য (#1534): key_env/fallback_key জোড়া সরে গেছে — কি এখন SSOT
    # রেজলভার থেকে আসে; তাই চুক্তি যাচাই: কেবল canonical/alias সেটে রেজলভ হয়।
    assert "key_env" not in entry and "fallback_key" not in entry
    assert entry["svc_env"] == MCP["canonical_service_id_env"]
    assert entry["default_svc"] is None
    rsk = _load("scripts/ci/render_service_keys.py")
    assert rsk.resolve_api_key({"RENDER_API_PAYKARI": "canon"}, "mcp") == "canon"
    assert rsk.resolve_api_key({"RENDER_API_KEY_PAYKARI": "alias"}, "mcp") == "alias"
    assert rsk.resolve_api_key({"RENDER_API_KEY_4": "retired"}, "mcp") is None


def test_runtime_account_service_binds_mcp_to_paykari(monkeypatch) -> None:
    svc_mod = pytest.importorskip("core.services.render_account_service")
    for name in ("RENDER_ACCOUNTS_JSON", "RENDER_API_PAYKARI", "RENDER_API_KEY_PAYKARI",
                 "RENDER_MCP_SVC_ID", "RENDER_PRIMARY_SVC_ID", "RENDER_PRIMARY_SERVICE_ID",
                 "RENDER_WORKER_SVC_ID", "RENDER_WORKER_SERVICE_ID",
                 "RENDER_SCRAPER_SVC_ID", "RENDER_SCRAPER_SERVICE_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RENDER_MCP_SERVICE_ID", "srv-live")
    monkeypatch.setenv("RENDER_API_KEY_PAYKARI", "alias-only")
    monkeypatch.setenv("RENDER_API_KEY_4", "retired")
    accounts = svc_mod.RenderAccountService.get_configured_accounts()
    mcp = next(a for a in accounts if a["role"] == "mcp")
    assert mcp == {**mcp, "service_id": "srv-live", "api_key_env": "RENDER_API_KEY_PAYKARI"}
    monkeypatch.setenv("RENDER_API_PAYKARI", "canonical")
    mcp = next(a for a in svc_mod.RenderAccountService.get_configured_accounts() if a["role"] == "mcp")
    assert mcp["api_key_env"] == "RENDER_API_PAYKARI"
