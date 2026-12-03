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
    """বাংলা (#1372 মালিকের সিদ্ধান্ত): success লগ PR/main/schedule — কোনো ইভেন্টেই মোছা নয়।"""
    assert purge.classify_run(_run(1, "success", age_h=24 * 30), NOW)[0] == "keep"
    assert purge.classify_run(_run(2, "failure", age_h=47), NOW)[0] == "keep"
    assert purge.classify_run(_run(3, "failure", age_h=49), NOW)[0] == "delete"
    assert purge.classify_run(_run(4, "timed_out", age_h=49), NOW)[0] == "delete"
    assert purge.classify_run(_run(5, "success", event="schedule", age_h=49), NOW)[0] == "keep"
    assert purge.classify_run(_run(6, "success", event="schedule", age_h=10), NOW)[0] == "keep"
    assert purge.classify_run(_run(8, "success", event="push", age_h=24 * 90), NOW)[0] == "keep"
    assert purge.classify_run(_run(9, "failure", event="schedule", age_h=49), NOW)[0] == "delete"
    assert purge.classify_run(_run(10, "cancelled", event="schedule", age_h=49), NOW)[0] == "delete"
    assert purge.classify_run(_run(7, "cancelled"), NOW)[0] == "other"


def test_protected_workflows_and_active_runs_never_deleted():
    assert purge.classify_run(_run(1, "failure", age_h=999, path="db-backup.yml"), NOW)[0] == "keep"
    # বাংলা (#1472): deploy-rollback-এর artifact নেই — পুরোনো failure মোছা যায়, success থাকে।
    assert purge.classify_run(_run(3, "failure", age_h=49, path="deploy-rollback.yml"), NOW)[0] == "delete"
    assert purge.classify_run(_run(4, "success", age_h=999, path="deploy-rollback.yml"), NOW)[0] == "keep"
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


def test_push_mode_queries_immediate_pool_plus_aged_failures_never_success():
    """বাংলা (#1372 মালিকের সিদ্ধান্ত): push-এও ২ দিনের পুরোনো failure drain হয়; success কোয়েরি কখনো নয়।"""
    immediate = purge.run_queries(NOW, "immediate", 2, 2)
    full = purge.run_queries(NOW, "full", 2, 2)
    assert all(q.startswith("status=") for q in immediate)
    assert not any("event=schedule" in q for q in immediate)
    assert {q.split("&")[0] for q in immediate if "created=<" in q} == {
        f"status={c}" for c in purge.FAILURE_CONCLUSIONS}
    assert any("event=schedule" in q for q in full) and any("status=failure&created=<" in q for q in full)
    assert not any("success" in q for q in immediate + full)
    # push মোডে বয়স-ভিত্তিক কোয়েরি ১ পেজ (API খরচ সীমিত); full মোডে ৩ পেজ
    aged = next(q for q in immediate if "created=<" in q)
    assert purge.query_pages(aged, "immediate") == 1
    assert purge.query_pages(aged, "full") == 3
    assert purge.query_pages("status=cancelled", "immediate") == 3


def test_push_mode_drains_bounded_oldest_aged_failures_first():
    """বাংলা: push মোডে aged_batch-এর বেশি পুরোনো failure নয়; পুরোনোতম আগে; success অক্ষত।"""
    runs = [_run(i, "failure", age_h=48 + i) for i in range(1, 41)]
    runs += [_run(100 + i, "success", age_h=24 * 30) for i in range(5)]
    doomed = purge.select_deletions(runs, NOW, max_aged=25)
    ids = [int(r["id"]) for r, _ in doomed]
    assert len(ids) == 25
    assert ids == list(range(40, 15, -1))  # পুরোনোতম (বড় age) আগে
    assert not any(i >= 100 for i in ids)


def test_immediate_purge_caps_aged_batch_but_keeps_other_pool(monkeypatch):
    """বাংলা: aged cap শুধু বয়স-ভিত্তিক মোছায়; cancelled পুলের নিয়ম অপরিবর্তিত।"""
    runs = [_run(i, "failure", age_h=48 + i) for i in range(1, 31)]
    runs += [_run(200 + i, "cancelled", age_h=i) for i in range(1, 13)]
    runs += [_run(300, "success", event="schedule", age_h=24 * 10)]
    summary = purge.purge_workflow_runs("o/r", "fake", mode="immediate", aged_batch=5,
                                        runs_override=runs, dry_run=True)
    assert summary["eligible"] == 5 + 2
    full = purge.purge_workflow_runs("o/r", "fake", mode="full", runs_override=runs, dry_run=True)
    assert full["eligible"] == 30 + 2


def test_single_janitor_covers_both_repos_without_duplicate_backup():
    """বাংলা (#1372): পাবলিকের log cleanup বাদ নয়; একক owner ও per-repo writer lock।"""
    import yaml

    jobs = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text())["jobs"]
    job = jobs["cleanup-pipeline-logs"]
    assert job["strategy"]["matrix"]["repo"] == [
        "Supremeai-bd/supremeai", "Supremeai-bd/supremeai-public"]
    assert job["strategy"]["fail-fast"] is False
    # বাংলা: main/nightly lane per-repo writer lock অক্ষত; শুধু PR noise lane প্রতি রানে আলাদা group।
    assert job["concurrency"] == {
        "group": "ci-log-cleanup-${{ matrix.repo }}"
                 "${{ github.event_name == 'pull_request' && format('-pr-{0}', github.run_id) || '' }}",
        "cancel-in-progress": False}
    assert "github.ref == 'refs/heads/main'" in job["if"]
    assert "github.event_name == 'schedule'" in job["if"]
    # বাংলা (মালিকের সিদ্ধান্ত — hourly cron নয়, PR-এ হালকা lane): PR-এ পূর্ণ janitor (archive/delete,
    # bundle) কখনো নয়; শুধু base-এর script দিয়ে non-blocking `--noise-only`।
    step = next(s for s in job["steps"] if "purge_stale_workflow_runs.py" in s.get("run", ""))
    assert step["if"] == "github.event_name != 'pull_request'"
    pr_step = next(s for s in job["steps"] if "--noise-only" in s.get("run", ""))
    assert pr_step["if"] == "github.event_name == 'pull_request'" and pr_step["continue-on-error"] is True
    assert "--archive none" in pr_step["run"] and "--mode" not in pr_step["run"]
    assert "pull_request.base.sha" in job["steps"][0]["with"]["ref"]
    assert "head.repo.full_name == github.repository" in job["if"]
    assert step["env"]["GH_REPO"] == "${{ matrix.repo }}"
    assert step["env"]["GH_TOKEN"] == (
        "${{ matrix.repo == github.repository && github.token || secrets.SELF_HEAL_PAT || secrets.SYNC_PAT }}")
    assert 'test -n "$GH_TOKEN"' in step["run"]
    assert "--archive none" not in step["run"]
    backup = next(s for s in job["steps"] if "git_history_backup.py" in s.get("run", ""))
    assert "matrix.repo == github.repository" in backup["if"]
    assert "github.event_name == 'schedule'" in backup["if"]


def test_listing_failure_is_not_reported_as_empty_success(monkeypatch):
    """বাংলা: 403/নেটওয়ার্ক ব্যর্থতায় শূন্য eligible বলে green নয়।"""
    import pytest

    def denied(*args, **kwargs):
        raise purge.urllib.error.URLError("HTTP 403 permission denied")

    monkeypatch.setattr(purge.urllib.request, "urlopen", denied)
    with pytest.raises(purge.urllib.error.URLError):
        purge.fetch_runs("o/r", "fake", "status=cancelled")


def test_unarchived_eligible_run_is_an_error_and_never_deleted(monkeypatch):
    """বাংলা: ব্যাকআপ ব্যর্থতার কারণে রাখা রানকে সফল cleanup দেখানো নিষিদ্ধ।"""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "y")
    deleted = []
    runs = [_run(i, "cancelled", age_h=i) for i in range(1, 13)]
    summary = purge.purge_workflow_runs("o/r", "fake", runs_override=runs,
        archiver=lambda _repo, _token, doomed: {11},
        deleter=lambda _repo, rid, _token: deleted.append(rid) or True)
    assert deleted == [11]
    assert summary["eligible"] == 2
    assert summary["archived_or_expired"] == 1
    assert summary["errors"] == 1


def test_partial_listing_failure_never_archives_or_deletes(monkeypatch):
    """বাংলা: প্রথম page সফল হলেও পরের page ব্যর্থ হলে কোনো আংশিক destructive plan নয়।"""
    import pytest

    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            import json
            return json.dumps({"workflow_runs": [_run(i, "cancelled") for i in range(100)]}).encode()

    calls = []
    def pages(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            return Response()
        raise purge.urllib.error.URLError("page two unavailable")

    monkeypatch.setattr(purge.urllib.request, "urlopen", pages)
    writes = []
    with pytest.raises(purge.urllib.error.URLError):
        purge.purge_workflow_runs("o/r", "fake",
            archiver=lambda *args: writes.append("archive"),
            deleter=lambda *args: writes.append("delete"))
    assert len(calls) == 2 and writes == []


RELAY = "cross-repo-issue-sync.yml"


def test_noise_relay_success_runs_older_than_one_hour_are_selected():
    """বাংলা (#1472 মালিকের সিদ্ধান্ত): relay-এর success লগ মূল্যহীন — ১ ঘণ্টা পর মোছা।"""
    runs = [_run(1, "success", age_h=2, path=RELAY), _run(2, "success", age_h=0.5, path=RELAY),
            _run(3, "failure", age_h=5, path=RELAY), _run(4, "success", age_h=5, path="unified-pipeline.yml"),
            dict(_run(5, "success", age_h=5, path=RELAY), status="in_progress")]
    assert [r["id"] for r in purge.select_noise(runs, NOW)] == [1]
    # সাধারণ নীতি অপরিবর্তিত: অন্য workflow-এর success কখনো নয়।
    assert purge.classify_run(_run(4, "success", age_h=24 * 90, path="unified-pipeline.yml"), NOW)[0] == "keep"


def test_noise_lane_deletes_without_archive_and_respects_budget():
    deleted: list[int] = []
    noise = [_run(i, "success", age_h=2 + i, path=RELAY) for i in range(1, 8)]

    def no_archive(_repo, _token, doomed):
        assert not doomed, "noise runs must not be archived"
        return set()

    summary = purge.purge_workflow_runs(
        "o/r", "t", runs_override=[], noise_override=noise, noise_max=5,
        archiver=no_archive, deleter=lambda repo, rid, tok: deleted.append(rid) or True)
    assert summary["noise_eligible"] == 5 and summary["noise_deleted"] == 5
    assert len(deleted) == 5 and summary["errors"] == 0


def test_noise_lane_dry_run_deletes_nothing():
    summary = purge.purge_workflow_runs(
        "o/r", "t", runs_override=[], noise_override=[_run(1, "success", age_h=3, path=RELAY)], dry_run=True,
        deleter=lambda *a: (_ for _ in ()).throw(AssertionError("dry run deleted")))
    assert summary["noise_eligible"] == 1 and summary["noise_deleted"] == 0


def test_noise_only_lane_never_touches_other_runs(monkeypatch):
    """বাংলা (PR-ইভেন্ট lane): --noise-only শুধু relay noise মোছে — অন্য রান fetch/archive/delete নয়।"""
    deleted: list[int] = []
    monkeypatch.setattr(purge, "fetch_runs", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched other runs")))
    stale_failure = _run(9, "failure", age_h=24 * 9, path="unified-pipeline.yml")

    def no_archive(*_a):
        raise AssertionError("noise-only lane must never archive")

    summary = purge.purge_workflow_runs(
        "o/r", "t", noise_only=True, runs_override=[stale_failure],
        noise_override=[_run(1, "success", age_h=2, path=RELAY)],
        archiver=no_archive, deleter=lambda repo, rid, tok: deleted.append(rid) or True)
    assert deleted == [1]
    assert summary["noise_only"] is True and summary["eligible"] == 0 and summary["errors"] == 0


def test_noise_fetch_does_not_rely_on_github_status_filter(monkeypatch):
    """বাংলা (২০২৬-১২-০৩): `status=success` filter-এর index কিছু রান লুকায় — query-তে status নেই,
    success/completed বাছাই select_noise() করে (in-progress/failure relay রান কখনো মোছা নয়)।"""
    import io
    import json as _json

    urls: list[str] = []
    batch = [
        _run(1, "success", age_h=5, path="cross-repo-issue-sync.yml"),
        _run(2, "failure", age_h=5, path="cross-repo-issue-sync.yml"),
        {**_run(3, "success", age_h=5, path="cross-repo-issue-sync.yml"), "status": "in_progress"},
    ]

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout=30):
        urls.append(req.full_url)
        return _Resp(_json.dumps({"workflow_runs": batch}).encode())

    monkeypatch.setattr(purge.urllib.request, "urlopen", fake_urlopen)
    picked = purge.fetch_noise_runs("o/r", "t", NOW, 1, 500)
    assert [r["id"] for r in picked] == [1]
    assert urls and all("status=" not in u and "created=<" in u for u in urls)


def test_cleanup_notice_reports_every_phase_count():
    """বাংলা: annotation-এ found/archived/deleted/noise সব গণনা; error থাকলে warning।"""
    summary = {"mode": "immediate", "scanned": 40, "eligible": 7, "archived_or_expired": 6,
               "deleted": 6, "errors": 0, "noise_eligible": 3, "noise_deleted": 3, "dry_run": False}
    line = purge.format_notice(summary)
    assert line.startswith("::notice title=Pipeline log cleanup::")
    for part in ("scanned=40", "eligible=7", "archived=6", "deleted=6", "noise=3/3", "errors=0"):
        assert part in line
    assert purge.format_notice({**summary, "errors": 1}).startswith("::warning ")
