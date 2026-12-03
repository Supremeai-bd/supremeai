"""Pipeline Log Cleanup Spec — retention policy + TelDrive archive-before-delete (fail-closed)."""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))
_spec = importlib.util.spec_from_file_location("purge_runs", ROOT / "scripts/ci/purge_stale_workflow_runs.py")
purge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(purge)

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def _run(rid: int, conclusion: str, *, event: str = "pull_request", age_h: float = 1, path: str = "x.yml") -> dict:
    created = (NOW - timedelta(hours=age_h)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": rid,
        "status": "completed",
        "conclusion": conclusion,
        "event": event,
        "created_at": created,
        "path": f".github/workflows/{path}",
        "name": path,
        "head_branch": "main",
    }


def test_success_kept_failure_and_schedule_deleted_after_two_days():
    assert purge.classify_run(_run(1, "success", age_h=24 * 30), NOW)[0] == "keep"
    assert purge.classify_run(_run(2, "failure", age_h=47), NOW)[0] == "keep"
    assert purge.classify_run(_run(3, "failure", age_h=49), NOW)[0] == "delete"
    assert purge.classify_run(_run(4, "timed_out", age_h=49), NOW)[0] == "delete"
    assert purge.classify_run(_run(5, "success", event="schedule", age_h=49), NOW)[0] == "delete"
    assert purge.classify_run(_run(6, "success", event="schedule", age_h=10), NOW)[0] == "keep"
    assert purge.classify_run(_run(7, "cancelled"), NOW)[0] == "other"


def test_protected_workflows_and_active_runs_never_deleted():
    assert purge.classify_run(_run(1, "failure", age_h=999, path="db-backup.yml"), NOW)[0] == "keep"
    running = dict(_run(2, "failure", age_h=999), status="in_progress")
    assert purge.classify_run(running, NOW)[0] == "keep"


def test_other_pool_keeps_newest_ten_and_deletes_rest_immediately():
    runs = [_run(i, "cancelled" if i % 2 else "skipped", age_h=i) for i in range(1, 16)]
    runs.append(runs[0])  # duplicate across queries is counted once
    doomed = purge.select_deletions(runs, NOW, keep_other=10)
    assert sorted(int(r["id"]) for r, _ in doomed) == [11, 12, 13, 14, 15]


def test_upload_failure_means_nothing_deleted():
    doomed = [(_run(9, "cancelled"), "x"), (_run(10, "cancelled"), "x")]

    def failing_upload(*_a, **_k):
        raise purge.teldrive_upload.TelDriveError("down")

    safe = purge.archive_runs("o/r", "t", doomed, downloader=lambda *_: b"zip", uploader=failing_upload)
    assert safe == set()



def test_download_network_error_keeps_run_instead_of_crashing():
    """বাংলা: blob-redirect TLS EOF/URLError → রান রাখা হবে (ডিলিট নয়), পুরো জব ক্র্যাশ নয়।"""

    def flaky(_repo, rid, _tok):
        if rid == 3:
            raise purge.urllib.error.URLError("EOF occurred in violation of protocol")
        return b"PK"

    sent: list[str] = []
    doomed = [(_run(3, "cancelled"), "x"), (_run(4, "cancelled"), "x")]
    safe = purge.archive_runs("o/r", "t", doomed, downloader=flaky, uploader=lambda _d, name, _c: sent.append(name))
    assert safe == {4} and sent == ["r-ci-logs-4-4.tar.gz"]

def test_expired_logs_are_safe_and_uploaded_bundle_contains_manifest():
    uploads: list[tuple[bytes, str]] = []
    doomed = [(_run(1, "cancelled"), "x"), (_run(2, "cancelled"), "x")]
    blobs = {1: None, 2: b"PK-zip"}
    safe = purge.archive_runs(
        "o/r", "t", doomed,
        downloader=lambda _repo, rid, _tok: blobs[rid],
        uploader=lambda data, name, _cap: uploads.append((data, name)),
    )
    assert safe == {1, 2}
    assert len(uploads) == 1 and uploads[0][1] == "r-ci-logs-2-2.tar.gz"


def test_purge_refuses_without_teldrive_and_deletes_only_archived(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELDRIVE_BOT_TOKEN", raising=False)
    deleted: list[int] = []
    runs = [_run(i, "cancelled", age_h=i) for i in range(1, 13)]
    blocked = purge.purge_workflow_runs("o/r", "t", runs_override=runs, deleter=lambda *_: deleted.append(1))
    assert blocked["errors"] == 2 and deleted == []

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "y")
    gone: list[int] = []
    res = purge.purge_workflow_runs(
        "o/r", "t", runs_override=runs,
        archiver=lambda _r, _t, doomed: {int(doomed[0][0]["id"])},
        deleter=lambda _r, rid, _t: gone.append(rid) or True,
    )
    assert res["deleted"] == 1 and gone == [11]


def test_push_mode_queries_only_immediate_pool():
    immediate = purge.run_queries(NOW, "immediate", 2, 2)
    full = purge.run_queries(NOW, "full", 2, 2)
    assert all(q.startswith("status=") and "created" not in q for q in immediate)
    assert any("event=schedule" in q for q in full) and any("status=failure&created=<" in q for q in full)
