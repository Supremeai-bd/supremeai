"""#1561 — AI Verified-Memory Write Guard-এর রিগ্রেশন-গার্ড টেস্ট (offline)।

চুক্তি:
  R  runtime choke-point — অনুমোদিত লেখক ছাড়া ai_verified_memories লেখা ব্লক
  S  static scanner — planted violation ধরা হয়; clean read ও sanctioned লেখক নয়
"""

from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
# বাংলা মন্তব্য: pytest-রানেও standalone-bootstrap-এর একই SSOT — scripts/ci path-এ এনে _repo_bootstrap import।
sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))

import _repo_bootstrap  # noqa: F401 — import-সাইড-ইফেক্ট (repo root on sys.path)

from scripts.ci import supabase_rest
from scripts.ci.ai_memory_write_guard import (
    AI_MEMORY_TABLE,
    STAGING_TABLE,
    AiMemoryWriteBlocked,
    assert_ai_memory_write_allowed,
    find_direct_write_violations,
    is_memory_write_target,
    normalize_rel_path,
    resolve_caller_file,
    run_selftest,
)


def test_sanctioned_writers_are_allowed():
    # বাংলা মন্তব্য: দুই SSOT লেখক + thin delegator — runtime allowlist এই তিনটিকে চেনে।
    for writer in (
        "scripts/ci/verify_decision_records.py",
        "scripts/ci/promote_decision_record.py",
        "scripts/ci/ingest_pr_knowledge.py",
    ):
        assert_ai_memory_write_allowed(str(REPO_ROOT / writer))


def test_unknown_writer_is_blocked_fail_closed():
    with pytest.raises(AiMemoryWriteBlocked):
        assert_ai_memory_write_allowed(str(REPO_ROOT / "core/rogue_writer.py"))
    # অমীমাংসিত caller-ও ব্লক — অনুমানে কখনো allow হয় না।
    with pytest.raises(AiMemoryWriteBlocked):
        assert_ai_memory_write_allowed("")
    # stack থেকে মীমাংসা: এই টেস্ট ফাইল নিজেই অজানা লেখক।
    with pytest.raises(AiMemoryWriteBlocked):
        assert_ai_memory_write_allowed()


def test_resolve_caller_file_returns_this_test():
    # বাংলা মন্তব্য: guard/passthrough ফ্রেম বাদ পড়ে সবচেয়ে ভেতরের এক্সটার্নাল ফ্রেম = এই টেস্ট।
    assert normalize_rel_path(resolve_caller_file()) == normalize_rel_path(Path(__file__))


def test_is_memory_write_target_matrix():
    assert is_memory_write_target(AI_MEMORY_TABLE, "POST") is True
    assert is_memory_write_target(f"{AI_MEMORY_TABLE}?select=*", "PATCH") is True
    assert is_memory_write_target(f"{AI_MEMORY_TABLE}?select=*", "GET") is False
    assert is_memory_write_target(STAGING_TABLE, "POST") is False
    assert is_memory_write_target("other_table", "DELETE") is False


OFFLINE_URL = "http://127.0.0.1:9"  # unroutable লোকাল পোর্ট — টেস্ট সম্পূর্ণ অফলাইন


def test_rest_upsert_blocks_direct_memory_write_from_unknown_caller(capsys):
    # বাংলা মন্তব্য: টেস্ট ফাইল = অজানা লেখক → choke-point False ফেরত দেয়, নেটওয়ার্কে যায় না।
    ok = supabase_rest.rest_upsert(
        OFFLINE_URL,
        "service-key",
        AI_MEMORY_TABLE,
        {"record_sha256": "abc", "decision": "x"},
        on_conflict="record_sha256",
    )
    assert ok is False
    err = capsys.readouterr().err
    assert "blocked" in err and AI_MEMORY_TABLE in err


def test_rest_upsert_staging_table_not_blocked_by_guard(capsys):
    # বাংলা মন্তব্য: staging টেবিল guard-এর আওতায় নয় — খারাপ url-এ শুধু কানেকশন সতর্কতা আসে।
    ok = supabase_rest.rest_upsert(
        OFFLINE_URL,
        "service-key",
        STAGING_TABLE,
        {"id": 1, "status": "pending_verification"},
        on_conflict="id",
    )
    assert ok is False  # unroutable লোকাল পোর্টে লেখা ব্যর্থ — কিন্তু guard-এ ব্লক নয়
    err = capsys.readouterr().err
    assert "blocked" not in err


def test_rest_json_blocks_write_verb_on_memory_path():
    with pytest.raises(AiMemoryWriteBlocked):
        supabase_rest.rest_json(
            OFFLINE_URL,
            "service-key",
            "POST",
            AI_MEMORY_TABLE,
            payload={"decision": "x"},
        )


def test_rest_json_allows_get_on_memory_path(monkeypatch):
    # বাংলা মন্তব্য: read-path মুক্ত — GET এ guard হস্তক্ষেপ করে না (fake urlopen দিয়ে অফলাইন প্রমাণ)।
    class _FakeResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps([{"record_sha256": "abc"}]).encode()

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: _FakeResp())
    rows = supabase_rest.rest_json(
        "https://offline-fake.supabase.invalid",
        "service-key",
        "GET",
        f"{AI_MEMORY_TABLE}?select=*",
    )
    assert rows == [{"record_sha256": "abc"}]


def test_static_scan_planted_violation_detected():
    # বাংলা মন্তব্য: planted violation ধরা হয়; clean read ও allowlisted লেখক ফাইল নয়।
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        scripts_dir = tmp_root / "scripts" / "ci"
        scripts_dir.mkdir(parents=True)
        (scripts_dir / "verify_decision_records.py").write_text(
            f'ok = _rest_upsert(url, key, "{AI_MEMORY_TABLE}", row, on_conflict="id")\n', encoding="utf-8"
        )
        core = tmp_root / "core"
        core.mkdir()
        (core / "planted_violation.py").write_text(
            f'result = rest_upsert(url, key, "{AI_MEMORY_TABLE}", row, on_conflict="id")\n', encoding="utf-8"
        )
        (core / "clean_read.py").write_text(
            f'endpoint = f"{{url}}/rest/v1/{AI_MEMORY_TABLE}?select=id"\n'
            'req = urllib.request.Request(endpoint, method="GET")\n',
            encoding="utf-8",
        )
        violations = find_direct_write_violations(root=tmp_root, scan_roots=("scripts", "core"))
        assert {v.path for v in violations} == {"core/planted_violation.py"}
        planted = next(v for v in violations)
        assert planted.line == 1
        assert "rest_upsert(" in planted.snippet


def test_live_tree_has_no_direct_write_violations():
    # বাংলা মন্তব্য: আজকের ট্রি ক্লিন — ভবিষ্যতে নতুন direct write-path ঢুকলে এই টেস্টই CI-তে ব্লক।
    assert find_direct_write_violations() == []


def test_selftest_entry_passes():
    assert run_selftest() is True


def test_normalize_rel_path_posix():
    assert normalize_rel_path(REPO_ROOT / "scripts" / "ci" / "supabase_rest.py") == "scripts/ci/supabase_rest.py"
    assert normalize_rel_path("/outside/file.py") == "outside/file.py" or normalize_rel_path(
        "/outside/file.py"
    ).endswith("outside/file.py")
