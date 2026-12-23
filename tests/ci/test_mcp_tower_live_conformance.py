"""Tests for ops/ci/mcp_tower_live_conformance.py (stale-build guard, offline).

# বাংলা মন্তব্য: লাইভ Tower-এ নেটওয়ার্ক কল করে না — শুধু pure লজিক
# (tools/list পার্স, stale নির্ণয়, diagnosis টেক্সট, exit-code ম্যাপিং)।
"""

from __future__ import annotations

import json

import pytest

from ops.ci.mcp_tower_live_conformance import (
    CANONICAL_WRITE_TOOLS,
    extract_tool_names,
    exit_code_for,
    stale_verdict,
)


def _tools_payload(names: list[str]) -> str:
    return json.dumps({"result": {"tools": [{"name": name} for name in names]}})


# লাইভ অবস্থার প্রতিলিপি (2026-12-23 প্রোব): 200 টুল, underscore নাম,
# canonical write টুল নেই।
STALE_LIVE_LIKE = [
    "status",
    "system_health",
    "github_create_issue",
    "github_list_prs",
    "github_read_file",
    "memory_learn",
    "render_list_services",
]

HEALTHY_FRESH_LIKE = [
    "status",
    "system_health",
    "github.create_issue",
    "github.list_prs",
    "github.read_file",
    "github.push_file",
    "github.create_branch",
    "github.create_pr",
    "memory_learn",
]


def test_stale_live_like_fixture_flags_stale():
    verdict = stale_verdict(STALE_LIVE_LIKE)
    assert verdict["stale"] is True
    assert verdict["missing_canonical_write_tools"] == list(CANONICAL_WRITE_TOOLS)
    assert verdict["retired_underscore_names_seen"] == ["github_create_issue", "github_list_prs"]
    assert verdict["below_min_tool_count"] is True


def test_healthy_fresh_fixture_is_not_stale():
    verdict = stale_verdict(HEALTHY_FRESH_LIKE)
    assert verdict["stale"] is False
    assert verdict["missing_canonical_write_tools"] == []
    assert verdict["retired_underscore_names_seen"] == []


def test_partial_drift_is_fail_loud():
    # একটি টুলও অনুপস্থিত হলে stale — আংশিক ডিপ্লয় নীরবে পাস করবে না।
    drifted = [name for name in HEALTHY_FRESH_LIKE if name != "github.create_pr"]
    verdict = stale_verdict(drifted)
    assert verdict["stale"] is True
    assert verdict["missing_canonical_write_tools"] == ["github.create_pr"]


def test_exit_code_mapping():
    assert exit_code_for(stale_verdict(STALE_LIVE_LIKE)) == 1
    assert exit_code_for(stale_verdict(HEALTHY_FRESH_LIKE)) == 0


def test_extract_tool_names_plain_json():
    names = extract_tool_names(_tools_payload(["a", "b"]))
    assert names == ["a", "b"]


def test_extract_tool_names_sse_framed():
    payload = "event: message\ndata: " + _tools_payload(["x", "y"]) + "\n\n"
    assert extract_tool_names(payload) == ["x", "y"]


def test_extract_tool_names_rejects_garbage():
    with pytest.raises(ValueError):
        extract_tool_names("")
    with pytest.raises(ValueError):
        extract_tool_names("not json at all")
    with pytest.raises(ValueError):
        extract_tool_names(json.dumps({"result": {"tools": []}}))


def test_verdict_carries_render_fix_context():
    # নির্ণয়ে ঠিক ধাপের প্রেক্ষাপট থাকা বাধ্যতামূলক — শুধু "ব্যর্থ" নয়।
    verdict = stale_verdict(STALE_LIVE_LIKE)
    assert verdict["render_service_id"] == "srv-dbv1u0ou01pc73cil0tg"
    assert verdict["old_root_dir"] == "infrastructure/mcp-control-plane"
    assert verdict["new_root_dir"] == "infra/mcp-control-plane"


def test_cli_self_test_passes():
    import subprocess
    import sys
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "ops" / "ci" / "mcp_tower_live_conformance.py"
    result = subprocess.run(
        [sys.executable, str(script), "--self-test"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "SELF-TEST OK" in result.stdout
