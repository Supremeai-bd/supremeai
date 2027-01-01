"""Architecture SSOT sync engine contract tests (issue #3170 Phase 1).

বাংলা: guardian-গ্রাফ → Supabase sync-সারি — admin-কলাম অছোঁয়া, chunk-অনুযায়ী upsert,
Redis ক্যাশ best-effort, CLI --check offline। সবই offline fake দিয়ে — কোনো নেটওয়ার্ক নেই।
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops" / "architecture"))

import ssot_sync as ssot  # noqa: E402

REPO = "Supremeai-bd/supremeai"


def _fake_report():
    # বাংলা: duck-typed guardian Report — গ্রাফ-কাঠামো হুবহু (modules/edges/reachable/entrypoints)।
    edge = lambda src, dst: SimpleNamespace(src=src, dst=dst)  # noqa: E731
    return SimpleNamespace(
        modules={"ops.ci.owner_approval": Path("x"), "apps.core.main": Path("y"),
                 "ops.ops.dead": Path("z")},
        edges=[edge("ops.ci.owner_approval", "apps.core.main"),
               edge("ops.ci.owner_approval", "apps.core.main"),  # dedup যাচাই
               edge("apps.core.main", "ops.ops.dead")],
        reachable={"ops.ci.owner_approval", "apps.core.main"},
        unreachable=["ops.ops.dead"],
        entrypoints_found=["apps.core.main"],
        floating=[], missing_refs=[], unverified_refs=[],
    )


def _rows():
    return ssot.build_rows(
        Path("."),
        graph_builder=lambda root: _fake_report(),
        cycles_finder=lambda report: [["ops.ops.dead"]],
        reacher=lambda report: report,  # বাংলা: ফেক-রিপোর্ট অতিরিক্ট রিচেবিলিটি-ধাপ ছাড়াই যায়।
    )


def test_build_rows_maps_graph_to_sync_columns_with_area_and_links():
    rows = {r["module_id"]: r for r in _rows()}
    oa = rows["ops.ci.owner_approval"]
    assert oa["area"] == "ops.ci" and oa["entrypoint"] is False and oa["in_cycle"] is False
    assert oa["reachable"] is True
    assert oa["links_out"] == ["apps.core.main"] and oa["links_out_count"] == 1  # dedup-যাচাই
    assert rows["apps.core.main"]["entrypoint"] is True
    assert rows["ops.ops.dead"]["in_cycle"] is True and rows["ops.ops.dead"]["reachable"] is False


def test_sync_rows_never_carry_admin_columns():
    # বাংলা (#3170-চুক্তি): upsert শুধু sync-কলাম পাঠায় — status/approved_*/note স্থায়ী অ্যাডমিন-অবস্থা।
    for row in _rows():
        assert set(row) <= set(ssot.SYNC_COLUMNS[:-1])  # synced_at কেবল upsert-সময়ে যোগ হয়
        assert "status" not in row and "approved_by" not in row and "note" not in row


def test_upsert_chunks_batches_and_writes_an_audit_row():
    rows = _rows()
    calls: list[tuple[str, str, Any]] = []

    def poster(key, endpoint, payload, headers):
        calls.append((endpoint, headers["Prefer"], payload))
        return None

    out = ssot.upsert_rows(rows, "https://sb.example", "tok", poster=poster)
    assert out == {"upserted": 3}
    upserts = [c for c in calls if "architecture_ssot?" in c[0]]
    assert len(upserts) == 1 and len(upserts[0][2]) == 3  # ৩ সারি < chunk-সীমা → এক ব্যাচ
    assert "on_conflict=module_id" in upserts[0][0]
    assert "merge-duplicates" in upserts[0][1]
    # বাংলা: chunk-সীমা ছাড়ালে ভাগ হয় — UPSERT_CHUNK-অনুযায়ী।
    calls.clear()
    big = rows * (ssot.UPSERT_CHUNK // 3 + 1)
    ssot.upsert_rows(big, "https://sb.example", "tok", poster=poster)
    assert len([c for c in calls if "architecture_ssot?" in c[0]]) == 2
    hist = [c for c in calls if "architecture_ssot_history" in c[0]]
    assert len(hist) == 1 and hist[0][2]["action"] == "sync" and hist[0][2]["actor"] == "ssot_sync"


def test_cache_rebuild_merges_approval_statuses_and_is_best_effort(capsys):
    rows = _rows()
    seen: dict[str, str] = {}

    def setter(url, token, argv):
        seen["url"] = url
        assert argv[0] == ssot.CACHE_KEY  # বাংলা: সেটার-হুক শাখায় [key, body]; TTL শুধু আসল Upstash SET-এ।
        payload = json.loads(argv[1])
        assert payload["modules"]["apps.core.main"]["status"] == "approved"  # live অ্যাডমিন-রায়
        assert payload["modules"]["ops.ops.dead"]["status"] == "unapproved"

    # বাংলা: Upstash env দিয়ে হিসের-সেটার কল হয় (monkeypatch-প্যাটার্নের বদলে env+setter-হুক)।
    import os
    os.environ["UPSTASH_REDIS_REST_URL"] = "https://redis.example"
    os.environ["UPSTASH_REDIS_REST_TOKEN"] = "rtok"
    assert ssot.rebuild_cache(rows, {"apps.core.main": "approved"},
                              setter=setter) == "primary"
    # ব্যর্থ-সহিষ্ণুতা: সব সেটার এক্সেপশন ছুঁড়লে None + warning, exit লাল নয়।
    def boom(url, token, argv):
        raise RuntimeError("down")

    assert ssot.rebuild_cache(rows, {}, setter=boom) is None
    assert "::warning::" in capsys.readouterr().err


def test_cli_check_and_json_run_offline_and_write_fails_closed(monkeypatch, capsys):
    canned = _rows()  # বাংলা: monkeypatch-এর আগেই বানাও — নইলে _rows→patched-build_rows চক্র হয়।
    monkeypatch.setattr(ssot, "build_rows", lambda *a, **k: list(canned))
    assert ssot.main(["--check"]) == 0
    assert "3 module" in capsys.readouterr().out
    assert ssot.main(["--json"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["modules"] == 3 and summary["entrypoints"] == 1
    # বাংলা: --write অনুমতি-ছাড়া নীরব নয় — exit 2 (fail-closed)।
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    with pytest.raises(SystemExit) as exc:
        ssot.main(["--write"])
    assert exc.value.code != 0
