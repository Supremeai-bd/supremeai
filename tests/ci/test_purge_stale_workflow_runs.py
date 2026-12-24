"""Pipeline Log Cleanup Spec — retention policy + TelDrive archive-before-delete (fail-closed)."""

from __future__ import annotations

import importlib.util
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops" / "ops"))
_spec = importlib.util.spec_from_file_location("purge_runs", ROOT / "ops/ci/purge_stale_workflow_runs.py")
purge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(purge)

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
RECEIPT = [{"message_id": 1, "sha256": "a" * 64, "file": "archive.tar.gz"}]


def _run(rid: int, conclusion: str, *, event: str = "pull_request", age_h: float = 1, path: str = "x.yml") -> dict:
    created = (NOW - timedelta(hours=age_h)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": rid,
        "status": "completed",
        "conclusion": conclusion,
        "event": event,
        "created_at": created,
        "updated_at": created,
        "head_sha": "a" * 40,
        "run_attempt": 1,
        "_pr": {"number": 7, "state": "closed", "merged_at": None, "labels": [], "head": {"sha": "b" * 40}},
        "path": f".github/workflows/{path}",
        "name": path,
        "head_branch": "main",
    }


def test_quiet_grace_and_unknown_or_protected_evidence_are_kept():
    """বাংলা: 48h grace run creation নয়, সর্বশেষ update/retry থেকে।"""
    for age in (1, 47.9):
        assert purge.classify_run(_run(1, "failure", age_h=age), NOW)[0] == "keep"
    assert purge.classify_run(_run(2, "failure", age_h=49), NOW)[0] == "pool"
    for run in [dict(_run(3, "failure", age_h=999), status="in_progress"),
                _run(4, "failure", age_h=999, path="db-backup.yml"),
                _run(5, "success", age_h=999, event="workflow_dispatch")]:
        assert purge.classify_run(run, NOW)[0] == "keep"


def test_other_pool_keeps_newest_ten_and_deduplicates():
    runs = [_run(i, "cancelled" if i % 2 else "skipped", age_h=72 + i) for i in range(1, 16)]
    runs.append(runs[0])
    assert [r["id"] for r, _ in purge.select_deletions(runs, NOW)] == [15, 14, 13, 12, 11]


def _purge(*args, **kwargs):
    # বাংলা: unit orchestration-এ live validation explicit stub; revalidate_run নিচে real API-shape test করে।
    kwargs.setdefault("validator", lambda *_: True)
    return purge.purge_workflow_runs(*args, **kwargs)


def test_upload_failure_means_nothing_deleted():
    doomed = [(_run(9, "cancelled"), "x"), (_run(10, "cancelled"), "x")]

    def failing_upload(*_a, **_k):
        raise purge.teldrive_upload.TelDriveError("down")

    safe = purge.archive_runs("o/r", "t", doomed, downloader=lambda *_: b"zip", uploader=failing_upload)
    assert safe == set()



def test_download_network_error_keeps_run_instead_of_crashing():
    """বাংলা: blob-redirect TLS EOF/URLError → রান রাখা হবে (ডিলিট নয়), পুরো জব ক্র্যাশ নয়।"""

    def flaky(_repo, rid, _tok, _attempt):
        if rid == 3:
            raise purge.urllib.error.URLError("EOF occurred in violation of protocol")
        return b"PK"

    sent: list[str] = []
    doomed = [(_run(3, "cancelled"), "x"), (_run(4, "cancelled"), "x")]
    safe = purge.archive_runs("o/r", "t", doomed, downloader=flaky, uploader=lambda _d, name, _c: sent.append(name) or RECEIPT)
    assert safe == {4} and sent == ["r-ci-logs-4-4.tar.gz"]

def test_expired_logs_are_safe_and_uploaded_bundle_contains_manifest():
    uploads: list[tuple[bytes, str]] = []
    doomed = [(_run(1, "cancelled"), "x"), (_run(2, "cancelled"), "x")]
    blobs = {1: None, 2: b"PK-zip"}
    safe = purge.archive_runs(
        "o/r", "t", doomed,
        downloader=lambda _repo, rid, _tok, _attempt: blobs[rid],
        uploader=lambda data, name, _cap: uploads.append((data, name)) or RECEIPT,
    )
    assert safe == {1, 2}
    assert len(uploads) == 1 and uploads[0][1] == "r-ci-logs-1-2.tar.gz"
    # বাংলা: expired log হলেও deletion receipt-এর manifest archive হওয়া বাধ্যতামূলক।


def test_purge_refuses_without_teldrive_and_deletes_only_archived(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELDRIVE_BOT_TOKEN", raising=False)
    deleted: list[int] = []
    runs = [_run(i, "cancelled", age_h=72 + i) for i in range(1, 13)]
    blocked = _purge("o/r", "t", runs_override=runs, deleter=lambda *_: deleted.append(1))
    # বাংলা (২০২৬-১২-১২ root-cause fix): fail-closed অপরিবর্তিত — একটি রানও মোছে না।
    # কিন্তু backup-অনুপস্থিতি এখন *job লাল* করে না; সেটি `skipped_no_archive`-এ
    # আলাদা করে রিপোর্ট হয় (নাহলে janitor-এর নিজের লাল রঙ আসল bug ঢেকে দেয়)।
    assert deleted == []
    assert blocked["errors"] == 0, "backup নেই মানে bug নয় — job লাল হওয়া উচিত নয়"
    assert blocked["skipped_no_archive"] == 2

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "y")
    gone: list[int] = []
    res = _purge(
        "o/r", "t", runs_override=runs,
        archiver=lambda _r, _t, doomed: {int(doomed[0][0]["id"])},
        deleter=lambda _r, rid, _t: gone.append(rid) or True,
    )
    assert res["deleted"] == 1 and gone == [12]


def test_push_mode_drains_bounded_oldest_beyond_failure_floor():
    runs = [_run(i, "failure", age_h=72 + i) for i in range(1, 41)]
    doomed = purge.select_deletions(runs, NOW, max_aged=25)
    assert [r["id"] for r, _ in doomed] == list(range(40, 15, -1))


def test_immediate_budget_and_full_budget_do_not_cut_newest_failure_floor():
    runs = [_run(i, "failure", age_h=72 + i) for i in range(1, 31)]
    immediate = _purge("o/r", "fake", mode="immediate", aged_batch=5, runs_override=runs, dry_run=True)
    full = _purge("o/r", "fake", mode="full", runs_override=runs, dry_run=True)
    assert immediate["eligible"] == 5 and full["eligible"] == 20


def test_single_janitor_covers_both_repos_without_duplicate_backup():
    """বাংলা (#1372): পাবলিকের log cleanup বাদ নয়; একক owner ও per-repo writer lock।"""

    # Bengali: log archival/deletion is owned by the independent ops lane, not deploy umbrella.
    jobs = yaml.safe_load((ROOT / ".github/workflows/_ci-ops-sync.yml").read_text())["jobs"]
    job = jobs["cleanup-pipeline-logs"]
    assert job["strategy"]["matrix"]["repo"] == [
        "Supremeai-bd/supremeai", "Supremeai-bd/supremeai-public"]
    assert job["strategy"]["fail-fast"] is False
    assert job["permissions"] == {"actions": "write", "contents": "read", "pull-requests": "read"}
    # বাংলা: main/nightly lane per-repo writer lock অক্ষত।
    assert job["concurrency"] == {"group": "ci-log-cleanup-${{ matrix.repo }}", "cancel-in-progress": False}
    assert "github.ref == 'refs/heads/main'" in job["if"]
    assert "github.event_name == 'schedule'" in job["if"]
    # বাংলা (#2220 অডিট): main push lane বাদ — push-প্রতি ~২০০s শুধু বারবার স্ক্যান (eligible ০–৩)। nightly full
    # mode একাই retention সামলায়, আর relay noise-এর জন্য `--noise-max 400` (relay ~৭০/দিন)।
    assert "github.event_name == 'push'" not in job["if"]
    # বাংলা (#2220 ধাপ ০): PR noise lane বাদ — PR-এ কোনো cleanup job নয় (Rank-1 PR প্রতি ~০.৮ runner-মিনিট)।
    assert "pull_request" not in job["if"]
    assert not any("--noise-only" in s.get("run", "") for s in job["steps"])
    step = next(s for s in job["steps"] if "purge_stale_workflow_runs.py" in s.get("run", ""))
    assert "if" not in step and "ref" not in (job["steps"][0].get("with") or {})
    assert step["env"]["GH_REPO"] == "${{ matrix.repo }}"
    assert step["env"]["GH_TOKEN"] == (
        "${{ matrix.repo == github.repository && github.token || secrets.SELF_HEAL_PAT || secrets.SYNC_PAT }}")
    assert 'test -n "$GH_TOKEN"' in step["run"]
    assert "--archive none" not in step["run"]
    assert '--max-deletions 50' in step["run"] and "--mode full" in step["run"]
    assert int(re.search(r"--noise-max (\d+)", step["run"]).group(1)) >= 300, "nightly-only noise lane needs headroom"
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
    runs = [_run(i, "cancelled", age_h=72 + i) for i in range(1, 13)]
    summary = _purge("o/r", "fake", runs_override=runs,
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
        _purge("o/r", "fake",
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
    # বাংলা: relay exception ordinary planner থেকে আলাদা; success এখন retention pool-এ।
    assert purge.classify_run(_run(4, "success", age_h=24 * 90, path="unified-pipeline.yml"), NOW)[0] == "pool"


def test_noise_lane_deletes_without_archive_and_respects_budget():
    deleted: list[int] = []
    noise = [_run(i, "success", age_h=2 + i, path=RELAY) for i in range(1, 8)]

    def no_archive(_repo, _token, doomed):
        assert not doomed, "noise runs must not be archived"
        return set()

    summary = _purge(
        "o/r", "t", runs_override=[], noise_override=noise, noise_max=5,
        archiver=no_archive, deleter=lambda repo, rid, tok: deleted.append(rid) or True)
    assert summary["noise_eligible"] == 5 and summary["noise_deleted"] == 5
    assert len(deleted) == 5 and summary["errors"] == 0


def test_noise_lane_dry_run_deletes_nothing():
    summary = _purge(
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

    summary = _purge(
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


@pytest.mark.parametrize("event", ["pull_request", "pull_request_target", "pull_request_review"])
def test_failure_floors_are_per_pr_and_workflow_not_global(event):
    rows = []
    for pr_number in (7, 8):
        for workflow in ("ci.yml", "claim.yml"):
            for i in range(1, 13):
                r = _run(len(rows) + 1, "failure", age_h=72 + i, path=workflow, event=event)
                r["_pr"]["number"] = pr_number
                rows.append(r)
    doomed = purge.select_deletions(rows, NOW)
    assert len(doomed) == 8
    for number in (7, 8):
        for workflow in ("ci.yml", "claim.yml"):
            assert len([r for r, _ in doomed if r["_pr"]["number"] == number and r["path"].endswith(workflow)]) == 2


def test_cancelled_runs_cannot_evict_last_ten_real_failures():
    rows = [_run(i, "cancelled", age_h=72 + i) for i in range(1, 30)]
    rows += [_run(100 + i, "failure", age_h=200 + i) for i in range(1, 13)]
    assert len([r for r, _ in purge.select_deletions(rows, NOW) if r["conclusion"] == "failure"]) == 2


@pytest.mark.parametrize("event,kept", [("schedule", 2), ("push", 10), ("workflow_run", 1), ("issue_comment", 1)])
def test_success_history_floors_and_independent_workflows(event, kept):
    rows = [_run(i, "success", age_h=72 + i, event=event) for i in range(1, 16)]
    assert [r["id"] for r, _ in purge.select_deletions(rows, NOW)] == list(range(15, kept, -1))
    assert purge.select_deletions([_run(90, "success", age_h=999, event=event, path="different.yml")], NOW) == []


def test_nightly_last_success_survives_failure_streak_without_keeping_all_failures():
    rows = [_run(i, "failure", event="schedule", age_h=72 + i) for i in range(1, 7)]
    rows.append(_run(9, "success", event="schedule", age_h=300))
    assert [r["id"] for r, _ in purge.select_deletions(rows, NOW)] == [6, 5, 4, 3]


def test_weekly_subarm_last_success_and_unresolved_failure_survive_daily_noise():
    rows = [_run(i, "success", event="schedule", age_h=72 + i, path="ops-maintenance.yml") for i in range(1, 8)]
    for r in rows:
        r["_jobs"] = [{"name": "daily", "status": "completed", "conclusion": "success"}]
    rows[4]["_jobs"].append({"name": "weekly", "status": "completed", "conclusion": "failure"})
    rows[5]["_jobs"].append({"name": "weekly", "status": "completed", "conclusion": "success"})
    assert [r["id"] for r, _ in purge.select_deletions(rows, NOW)] == [7, 4, 3]
    rows[4]["_jobs"][-1]["conclusion"] = "skipped"
    assert 5 in [r["id"] for r, _ in purge.select_deletions(rows, NOW)]
    rows[3].pop("_jobs")
    assert 4 not in [r["id"] for r, _ in purge.select_deletions(rows, NOW)]


@pytest.mark.parametrize("variant", ["active", "current_head", "held", "incident", "unknown_pr", "unknown_result",
                                     "missing_updated", "invalid_time", "future_update", "current_main", "backup",
                                     "manual", "dispatch", "tag", "unknown_event", "unknown_workflow"])
def test_protected_rows_never_enter_delete_plan(variant):
    rows = [_run(i, "failure", age_h=72 + i) for i in range(1, 13)]
    r = rows[-1]
    if variant == "active":
        r["status"] = "queued"
    elif variant == "current_head":
        r["_pr"]["state"], r["_pr"]["head"]["sha"] = "open", r["head_sha"]
    elif variant in {"held", "incident"}:
        r["_pr"]["labels"] = [{"name": "hold:manual" if variant == "held" else "retention:keep"}]
    elif variant == "unknown_pr":
        r.pop("_pr")
    elif variant == "unknown_result":
        r["conclusion"] = "new-result"
    elif variant == "missing_updated":
        r.pop("updated_at")
    elif variant == "invalid_time":
        r["updated_at"] = "2026-01-01T00:00:00"
    elif variant == "future_update":
        r["updated_at"] = (NOW + timedelta(hours=1)).isoformat()
    elif variant == "current_main":
        r["_current_main"] = True
    elif variant == "backup":
        r["path"] = ".github/workflows/db-backup.yml"
    elif variant in {"manual", "dispatch", "unknown_event"}:
        r["event"] = {"manual": "workflow_dispatch", "dispatch": "repository_dispatch", "unknown_event": "custom"}[variant]
    elif variant == "tag":
        r["event"], r["head_branch"] = "push", "v1.2.3"
    elif variant == "unknown_workflow":
        r["path"] = "dynamic/dependabot/update-graph"
    assert 12 not in [r["id"] for r, _ in purge.select_deletions(rows, NOW)]


def test_merged_final_head_success_is_preserved_but_not_all_intermediate_successes():
    rows = [_run(i, "success", age_h=72 + i) for i in range(1, 6)]
    for r in rows:
        r["_pr"]["merged_at"] = (NOW - timedelta(hours=60)).isoformat()
    rows[2]["head_sha"] = rows[2]["_pr"]["head"]["sha"]
    assert [r["id"] for r, _ in purge.select_deletions(rows, NOW)] == [5, 4, 2]
    rows[2]["_pr"]["merged_at"] = None
    assert 3 in [r["id"] for r, _ in purge.select_deletions(rows, NOW)]


def test_all_attempt_logs_and_expired_manifest_are_archived_before_safe_receipt():
    import io
    import json
    import tarfile

    run = dict(_run(7, "failure", age_h=99), run_attempt=3)
    downloads, uploads = [], []
    def downloader(repo, rid, token, attempt):
        downloads.append(attempt)
        return None if attempt == 2 else b"zip"
    safe = purge.archive_runs("o/r", "t", [(run, "old")], downloader=downloader,
                              uploader=lambda data, *_: uploads.append(data) or RECEIPT)
    assert safe == {7} and downloads == [1, 2, 3]
    with tarfile.open(fileobj=io.BytesIO(uploads[0]), mode="r:gz") as tar:
        assert tar.getnames() == ["run-7/attempt-1.zip", "run-7/attempt-3.zip", "manifest.json"]
        manifest = json.load(tar.extractfile("manifest.json"))[0]
    assert manifest["run_attempt"] == 3 and manifest["attempt_logs"]["2"] == "expired/unavailable"


@pytest.mark.parametrize("attempt", [None, 0, 51])
def test_invalid_attempt_evidence_cannot_become_archive_receipt(attempt):
    run = dict(_run(7, "failure"), run_attempt=attempt)
    assert purge.archive_runs("o/r", "t", [(run, "old")], downloader=lambda *_: b"zip",
                              uploader=lambda *_: pytest.fail("invalid run uploaded")) == set()


def test_failure_on_earlier_attempt_prevents_all_attempt_archive_receipt():
    run = dict(_run(7, "failure"), run_attempt=3)
    def unavailable(*args):
        if args[-1] == 2:
            raise purge.urllib.error.URLError("network down")
        return b"zip"
    assert purge.archive_runs("o/r", "t", [(run, "old")], downloader=unavailable,
                              uploader=lambda *_: pytest.fail("partial run uploaded")) == set()


def _api_fixture(monkeypatch, run, artifacts=None, mutate=None):
    from copy import deepcopy

    live = deepcopy(run)
    pr = live.pop("_pr", None)
    if pr:
        pr["base"] = {"repo": {"full_name": "o/r"}, "ref": "main"}
        run["_pr"] = deepcopy(pr)
    if mutate:
        mutate(live, pr)
    def get(repo, token, path):
        if path == "git/ref/heads/main":
            return {"object": {"sha": "f" * 40}}
        if path.startswith("pulls/"):
            return pr
        if path.endswith("/artifacts?per_page=100"):
            return artifacts if artifacts is not None else {"total_count": 0, "artifacts": []}
        if path == f"actions/runs/{run['id']}":
            return live
        raise AssertionError(path)
    monkeypatch.setattr(purge, "get_json", get)
    return live, pr


@pytest.mark.parametrize("artifacts,allowed", [({"total_count": 0, "artifacts": []}, True),
    ({"total_count": 1, "artifacts": [{"expired": True}]}, True),
    ({"total_count": 1, "artifacts": [{"expired": False}]}, False),
    ({"total_count": 101, "artifacts": [{"expired": True}]}, False), ({}, False)])
def test_live_artifact_guard_including_missing_and_truncated_evidence(monkeypatch, artifacts, allowed):
    run = _run(77, "failure", age_h=999)
    _api_fixture(monkeypatch, run, artifacts)
    assert purge.revalidate_run("o/r", "t", run) is allowed


@pytest.mark.parametrize("change", ["attempt", "running", "updated", "head", "hold", "state"])
def test_live_mutation_after_plan_or_archive_defers_delete(monkeypatch, change):
    run = _run(77, "failure", age_h=999)
    def mutate(live, pr):
        if change == "attempt":
            live["run_attempt"] = 2
        elif change == "running":
            live["status"] = "in_progress"
        elif change == "updated":
            live["updated_at"] = NOW.isoformat()
        elif change == "head":
            pr["head"]["sha"] = "c" * 40
        elif change == "hold":
            pr["labels"] = [{"name": "hold:incident"}]
        else:
            pr["state"] = "open"
    _api_fixture(monkeypatch, run, mutate=mutate)
    assert purge.revalidate_run("o/r", "t", run) is False


def test_revalidation_after_archive_is_mandatory(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "y")
    archived, deleted = [], []
    rows = [_run(i, "failure", age_h=72 + i) for i in range(1, 12)]
    def archive(repo, token, doomed):
        archived.extend(r["id"] for r, _ in doomed)
        return set(archived)
    result = _purge("o/r", "t", runs_override=rows, archiver=archive,
                    validator=lambda *_: not archived, deleter=lambda *args: deleted.append(args) or True)
    assert archived == [11] and deleted == [] and result["deleted"] == 0


def test_dry_run_performs_no_archive_or_delete_and_reports_blocked_artifacts():
    rows = [_run(i, "failure", age_h=72 + i) for i in range(1, 13)]
    summary = _purge("o/r", "t", runs_override=rows, dry_run=True,
                     validator=lambda repo, token, run: run["id"] != 12,
                     archiver=lambda *_: pytest.fail("dry run archived"), deleter=lambda *_: pytest.fail("dry run deleted"))
    assert summary["eligible"] == 1 and summary["deferred"] == 1 and summary["deleted"] == 0


@pytest.mark.parametrize("kwargs", [{"keep_other": 9}, {"aged_batch": -1}, {"max_deletions": -1},
                                    {"noise_hours": 0}, {"archive": "none"}])
def test_floor_and_archive_bypass_cannot_be_lowered_by_cli_parameters(kwargs):
    with pytest.raises(ValueError):
        _purge("o/r", "t", runs_override=[], **kwargs)


@pytest.mark.parametrize("receipt", [None, [], [{}], [{"message_id": 1}], [{"message_id": 0, "sha256": "a" * 64}]])
def test_unconfirmed_upload_never_authorizes_whole_run_delete(receipt):
    safe = purge.archive_runs("o/r", "t", [(_run(7, "failure"), "old")], downloader=lambda *_: b"zip",
                              uploader=lambda *_: receipt)
    assert safe == set()


def test_collector_uses_each_workflow_and_caches_pr_evidence(monkeypatch):
    calls = []
    pr = _run(1, "failure")["_pr"]
    pr["base"] = {"repo": {"full_name": "o/r"}, "ref": "main"}
    def get(repo, token, path):
        calls.append(path)
        if path == "actions/workflows?per_page=100":
            return {"total_count": 2, "workflows": [{"id": 1, "path": "ci.yml"}, {"id": 2, "path": "ops-maintenance.yml"}]}
        if path == "git/ref/heads/main":
            return {"object": {"sha": "f" * 40}}
        if path == "pulls/7":
            return pr
        if path.endswith("/jobs?per_page=100"):
            return {"total_count": 1, "jobs": [{"name": "weekly", "status": "completed", "conclusion": "success"}]}
        raise AssertionError(path)
    def runs(repo, token, query, max_pages, workflow_id):
        assert query == "" and max_pages == 3
        if workflow_id == 1:
            return [dict(_run(i, "failure"), pull_requests=[{"number": 7}]) for i in (1, 2)]
        return [_run(3, "success", event="schedule", path="ops-maintenance.yml")]
    monkeypatch.setattr(purge, "get_json", get)
    monkeypatch.setattr(purge, "fetch_runs", runs)
    rows = purge.collect_runs("o/r", "t", "full")
    assert len(rows) == 3 and rows[0]["_pr"] == pr
    assert calls.count("pulls/7") == 1 and rows[2]["_jobs"][0]["name"] == "weekly"


def test_ambiguous_commit_pr_mapping_is_kept_not_guessed(monkeypatch):
    def get(repo, token, path):
        if path.startswith("actions/workflows"):
            return {"total_count": 1, "workflows": [{"id": 1, "path": "ci.yml"}]}
        if path == "git/ref/heads/main":
            return {"object": {"sha": "f" * 40}}
        if path.startswith("commits/"):
            return [{"number": 7}, {"number": 8}]
        raise AssertionError(path)
    row = _run(1, "failure", age_h=999)
    row.pop("_pr")
    monkeypatch.setattr(purge, "get_json", get)
    monkeypatch.setattr(purge, "fetch_runs", lambda *args, **kwargs: [row])
    rows = purge.collect_runs("o/r", "t", "full")
    assert "_pr" not in rows[0] and purge.classify_run(rows[0], NOW)[0] == "keep"


def test_malformed_or_incomplete_workflow_listing_prevents_any_delete(monkeypatch):
    monkeypatch.setattr(purge, "get_json", lambda repo, token, path:
                        {"total_count": 2, "workflows": []} if path.startswith("actions/") else {"object": {"sha": "f" * 40}})
    with pytest.raises(ValueError):
        _purge("o/r", "t", noise_max=0, deleter=lambda *_: pytest.fail("incomplete listing deleted"))


def test_api_permission_error_in_recheck_keeps_run_and_reports_error():
    def denied(*_):
        raise purge.urllib.error.HTTPError("https://api.github.com", 403, "denied", {}, None)
    rows = [_run(i, "failure", age_h=72 + i) for i in range(1, 12)]
    result = _purge("o/r", "t", runs_override=rows, validator=denied,
                    deleter=lambda *_: pytest.fail("unknown evidence deleted"), dry_run=True)
    assert result["eligible"] == 0 and result["errors"] == 1 and result["deferred"] == 1


def test_recent_relay_retry_gets_a_new_quiet_grace():
    row = _run(7, "success", age_h=999, path=RELAY)
    row["updated_at"] = NOW.isoformat()
    assert purge.select_noise([row], NOW) == []


def test_current_main_head_is_checked_again_before_deleting_push_run(monkeypatch):
    row = _run(7, "failure", age_h=999, event="push")
    def get(repo, token, path):
        return row if path.startswith("actions/runs") else {"object": {"sha": row["head_sha"]}}
    monkeypatch.setattr(purge, "get_json", get)
    assert purge.revalidate_run("o/r", "t", row) is False


def test_unknown_metadata_cannot_replace_a_known_failure_in_the_ten_run_floor():
    rows = [_run(i, "failure", age_h=72 + i) for i in range(1, 12)]
    rows[0].pop("updated_at")
    assert purge.select_deletions(rows, NOW) == []


# ── owner policy (২০২৬-১২-১২): --dedupe-failures + --nightly-keep ──────────────────────────


def _sig(i, jobs=None, branch="main", path=".github/workflows/ci.yml", event="push", con="failure", age_h=None):
    """বাংলা: signature-টেস্টের হেল্পার — ব্যর্থ job-সহ রান।"""
    # বাংলা: বড় id = নতুন রান (age কম), যাতে "শেষ কয়েকটি" বোঝানো সহজ হয়।
    row = _run(i, con, event=event, age_h=age_h if age_h is not None else 200 - i, path=path)
    row["head_branch"] = branch
    if jobs is not None:
        row["_jobs"] = [{"name": j, "status": "completed", "conclusion": "failure"} for j in jobs]
    return row


def test_dedupe_failures_keeps_first_and_recent_only():
    """বাংলা: একই job বারবার ব্যর্থ হলে মাঝের পুনরাবৃত্তিগুলো মোছা হয়, প্রথম/শেষ থাকে।"""
    rows = [_sig(i, jobs=["Tier 2: Heavy Test Battery"]) for i in range(1, 41)]
    kept = purge.failure_keep_ids(rows)
    assert 1 in kept, "ভাঙা শুরুর প্রমাণ হারানো যাবে না"
    assert {39, 40} <= kept, "শেষ ২টি ব্যর্থতা (এখনো ভাঙা?) হারানো যাবে না"
    assert len(kept) <= purge.FAILURE_KEEP_TAIL + 1, "ডুপ্লিকেট কমেনি — dedupe কাজ করছে না"


def test_dedupe_off_by_default_keeps_every_failure():
    """বাংলা: ফ্ল্যাগ না দিলে আগের আচরণই — কোনো ব্যর্থতা বাদ যায় না।"""
    rows = [_sig(i, jobs=["X"]) for i in range(1, 41)]
    doomed = purge.select_deletions(rows, NOW)
    assert len(doomed) == 30, "ডিফল্টে per-scope floor 10 অপরিবর্তিত হওয়া উচিত"


def test_dedupe_on_deletes_far_more_than_default():
    """বাংলা: --dedupe-failures দিলে একই-ধরনের flood অনেক ছোট হয়।"""
    rows = [_sig(i, jobs=["X"]) for i in range(1, 41)]
    default = len(purge.select_deletions(rows, NOW))
    deduped = len(purge.select_deletions(rows, NOW, dedupe_failures=True))
    # বাংলা: ৪০টি রান → ডিফল্টে ৩০টি (floor 10), dedupe-এ ৩৭টি (প্রথম + শেষ ২)
    assert deduped == 37, deduped
    assert deduped > default, (deduped, default)


def test_dedupe_never_groups_different_prs_or_workflows():
    """বাংলা: আলাদা PR / আলাদা workflow কখনো "একই ডুপ্লিকেট" নয়।"""
    rows = []
    for pr in (7, 8):
        for wf in ("ci.yml", "claim.yml"):
            for i in range(1, 13):
                r = _sig(len(rows) + 1, jobs=["X"], path=f".github/workflows/{wf}", event="pull_request")
                r["_pr"]["number"] = pr
                rows.append(r)
    kept = purge.failure_keep_ids(rows)
    # ৪টি স্বতন্ত্র গ্রুপ, প্রতিটির ১২টি রান → প্রতিটি গ্রুপ আলাদাভাবে রাখা হবে
    for pr in (7, 8):
        for wf in ("ci.yml", "claim.yml"):
            group = [r for r in rows if r["_pr"]["number"] == pr and r["path"].endswith(wf)]
            assert any(r["id"] in kept for r in group), (pr, wf)


def test_dedupe_noop_without_job_metadata_is_fail_safe():
    """বাংলা: job-metadata না থাকলে একই scope-এর ব্যর্থতারা একই গ্রুপে পড়ে —
    কখনো বেশি মোছে না (fail-safe)।"""
    rows = [_sig(i) for i in range(1, 21)]
    kept = purge.failure_keep_ids(rows)
    assert 1 in kept and 20 in kept


def test_dedupe_never_touches_success_cancelled_or_inflight():
    """বাংলা: dedupe শুধু ব্যর্থ রানে কাজ করে — success/cancelled/চলমান অপরিবর্তিত।"""
    rows = [_sig(i, jobs=["X"], con="success") for i in range(1, 6)]
    rows += [_sig(i, jobs=["X"], con="cancelled") for i in range(6, 11)]
    kept = purge.failure_keep_ids(rows)
    assert kept == set(), "success/cancelled কখনো failure-signature-এ পড়বে না"


def test_nightly_keep_flag_raises_the_floor():
    """বাংলা: --nightly-keep 10 দিলে nightly ইতিহাস ২-এর বদলে ১০টি থাকে।"""
    rows = [_run(i, "success", event="schedule", age_h=72 + i) for i in range(1, 21)]
    assert len(purge.select_deletions(rows, NOW)) == 18          # default floor 2
    assert len(purge.select_deletions(rows, NOW, nightly_keep=10)) == 10


def test_post_archive_clean_recheck_deferral_is_not_an_error(monkeypatch):
    """বাংলা (#2692/OA-036): TelDrive আপলোডের মাঝে PR/রান বদলালে validator পরিষ্কার False দেয় —
    ডিলিট না করে deferred বাড়াবে, errors=0 থাকবে (exit 1 নয়)।"""
    rows = [_run(i, "success", event="push", age_h=72 + i) for i in range(1, 13)]
    calls = {"n": 0}

    def flipping_validator(_repo, _token, _run):
        calls["n"] += 1
        # প্রথম দুইবার (initial filter) True, পরের দুইবার (post-archive delete check) False
        return calls["n"] <= 2

    deleted_ids = []
    monkeypatch.setattr(purge.teldrive_upload, "is_configured", lambda: True)
    summary = purge.purge_workflow_runs(
        "Supremeai-bd/supremeai-public",
        "tok",
        runs_override=rows,
        noise_override=[],
        archiver=lambda _r, _t, doomed: {int(r["id"]) for r, _ in doomed},
        deleter=lambda _r, rid, _t: deleted_ids.append(rid) or True,
        validator=flipping_validator,
    )
    assert deleted_ids == []
    assert summary["archived_or_expired"] == 2
    assert summary["deleted"] == 0
    assert summary["deferred"] == 2
    assert summary["errors"] == 0
