"""Tests for ops/ci/mcp_tower_live_conformance.py (stale-build guard, offline).

# বাংলা মন্তব্য: লাইভ Tower-এ নেটওয়ার্ক কল করে না — শুধু pure লজিক
# (tools/list পার্স, stale নির্ণয়, diagnosis টেক্সট, exit-code ম্যাপিং)।
"""

from __future__ import annotations

import json

import pytest

import ops.ci.mcp_tower_live_conformance as conformance
from ops.ci.mcp_tower_live_conformance import (
    CANONICAL_WRITE_TOOLS,
    extract_next_cursor,
    extract_tool_names,
    exit_code_for,
    probe_live,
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
    # বাংলা: Tower server.tool ডটকে আন্ডারস্কোরে স্যানিটাইজ করে — wire-নাম আন্ডারস্কোরই canonical।
    "github_create_issue",
    "github_list_prs",
    "github_read_file",
    "github_push_file",
    "github_create_branch",
    "github_create_pr",
    "memory_learn",
]


def test_stale_live_like_fixture_flags_stale():
    verdict = stale_verdict(STALE_LIVE_LIKE)
    assert verdict["stale"] is True
    assert verdict["missing_canonical_write_tools"] == list(CANONICAL_WRITE_TOOLS)
    # বাংলা: github_create_issue/github_list_prs ফ্রেশ বিল্ডের বৈধ wire-নাম (ডট→আন্ডারস্কোর
    # স্যানিটাইজ) — retired মার্কার নয়; stale ধরা পড়ে canonical write টুল অনুপস্থিতিতে।
    assert verdict["retired_underscore_names_seen"] == []
    assert verdict["below_min_tool_count"] is True


def test_healthy_fresh_fixture_is_not_stale():
    verdict = stale_verdict(HEALTHY_FRESH_LIKE)
    assert verdict["stale"] is False
    assert verdict["missing_canonical_write_tools"] == []
    assert verdict["retired_underscore_names_seen"] == []


def test_partial_drift_is_fail_loud():
    # একটি টুলও অনুপস্থিত হলে stale — আংশিক ডিপ্লয় নীরবে পাস করবে না।
    drifted = [name for name in HEALTHY_FRESH_LIKE if name != "github_create_pr"]
    verdict = stale_verdict(drifted)
    assert verdict["stale"] is True
    assert verdict["missing_canonical_write_tools"] == ["github_create_pr"]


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


# --- pagination (#2694 তদন্ত): tools/list একাধিক পাতায় আসে ---------------------

def _page_payload(names: list[str], next_cursor: object = None) -> str:
    result: dict[str, object] = {"tools": [{"name": n} for n in names]}
    if next_cursor is not None:
        result["nextCursor"] = next_cursor
    return json.dumps({"result": result})


def _fake_tower(pages: dict[object, str]):
    """tools/list cursor -> পাতা; initialize/notification সফল।"""

    def post(base_url, payload, session):
        method = payload.get("method")
        if method == "initialize":
            return 200, {"mcp-session-id": "s1"}, json.dumps({"result": {}})
        if method == "notifications/initialized":
            return 202, {}, ""
        cursor = (payload.get("params") or {}).get("cursor")
        if cursor not in pages:
            return 500, {}, "no such page"
        return 200, {}, pages[cursor]

    return post


def test_extract_next_cursor_plain_and_sse():
    assert extract_next_cursor(_page_payload(["a"], 200)) == 200
    assert extract_next_cursor(_page_payload(["a"])) is None
    assert extract_next_cursor(_page_payload(["a"], "")) is None
    sse = "event: message\ndata: " + _page_payload(["a"], "abc") + "\n\n"
    assert extract_next_cursor(sse) == "abc"


def test_probe_reads_every_page_and_sees_canonical_tools_on_page_two(monkeypatch):
    pages = {
        None: _page_payload(["status", "github_create_issue"], 200),
        200: _page_payload(list(CANONICAL_WRITE_TOOLS), None),
    }
    monkeypatch.setattr(conformance, "_post_json", _fake_tower(pages))
    code, names = probe_live("https://tower.example/mcp/arena-1")
    assert code == 0
    assert set(CANONICAL_WRITE_TOOLS) <= set(names)
    assert stale_verdict(names)["stale"] is False


def test_probe_still_reports_stale_when_canonical_tools_are_on_no_page(monkeypatch):
    pages = {
        None: _page_payload(["status", "github_create_issue"], 200),
        200: _page_payload(["github_list_prs"], None),
    }
    monkeypatch.setattr(conformance, "_post_json", _fake_tower(pages))
    code, names = probe_live("https://tower.example/mcp/arena-1")
    assert code == 0
    assert stale_verdict(names)["stale"] is True


def test_probe_fails_loud_on_cursor_loop(monkeypatch):
    pages = {
        None: _page_payload(["status"], 200),
        200: _page_payload(["github_list_prs"], 200),
    }
    monkeypatch.setattr(conformance, "_post_json", _fake_tower(pages))
    assert probe_live("https://tower.example/mcp/arena-1") == (2, [])


def test_probe_fails_loud_when_page_cap_is_exceeded(monkeypatch):
    # প্রতিটি পাতা নতুন cursor দেয় — সীমা ছাড়ালে অনুমান না করে ব্যর্থ।
    pages = {None: _page_payload(["status"], 1)}
    for i in range(1, 100):
        pages[i] = _page_payload(["status"], i + 1)
    monkeypatch.setattr(conformance, "_post_json", _fake_tower(pages))
    monkeypatch.setattr(conformance, "_MAX_TOOL_PAGES", 5)
    assert probe_live("https://tower.example/mcp/arena-1") == (2, [])


def test_probe_fails_loud_when_a_later_page_errors(monkeypatch):
    pages = {None: _page_payload(["status"], 200)}  # cursor 200 পাতা নেই -> HTTP 500
    monkeypatch.setattr(conformance, "_post_json", _fake_tower(pages))
    assert probe_live("https://tower.example/mcp/arena-1") == (2, [])
