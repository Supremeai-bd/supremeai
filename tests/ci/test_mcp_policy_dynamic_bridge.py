"""Tests for TASK 12b B2 dynamic tool_access_policy bridge in mcp_policy.py."""

from __future__ import annotations

import sys
from pathlib import Path

APPS_DIR = str(Path(__file__).resolve().parents[2] / "apps")
if APPS_DIR not in sys.path:
    sys.path.insert(0, APPS_DIR)

from core.mcp_runtime.mcp_policy import evaluate_tool, evaluate_tool_with_dynamic_policy


def test_dynamic_deny_overrides_static_allow():
    base_decision, base_risk = evaluate_tool("system_health")
    assert base_decision != "DENY"
    grants = [("role", "agent", "system_health", "deny", 100)]
    dec, risk = evaluate_tool_with_dynamic_policy("system_health", role="agent", grants=grants)
    assert dec == "DENY"
    assert risk == base_risk


def test_client_scope_beats_role_scope():
    grants = [
        ("role", "agent", "system_health", "allow", 100),
        ("client", "gemini-1", "system_health", "deny", 50),
    ]
    dec, _ = evaluate_tool_with_dynamic_policy("system_health", role="agent", client_id="gemini-1", grants=grants)
    assert dec == "DENY"


def test_empty_grants_denies_under_single_rule():
    # Explicit grant list operative → no row for agent = not in role tool set.
    dec, _ = evaluate_tool_with_dynamic_policy("system_health", role="agent", client_id="gemini-1", grants=[])
    assert dec == "DENY"


def test_explicit_allow_and_name_normalization():
    grants = [("role", "agent", "github.create_pr", "allow", 100)]
    dec, risk = evaluate_tool_with_dynamic_policy("github_create_pr", role="agent", grants=grants)
    assert dec == "ALLOW"
    assert risk == evaluate_tool("github_create_pr")[1]


def test_admin_role_allow_all_without_row():
    dec, _ = evaluate_tool_with_dynamic_policy("system_health", role="admin", grants=[])
    assert dec == "ALLOW"
