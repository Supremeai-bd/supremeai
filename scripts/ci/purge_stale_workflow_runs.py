#!/usr/bin/env python3
"""
scripts/ci/purge_stale_workflow_runs.py
=======================================
Pipeline log retention (`cleanup-pipeline-logs` job in unified-pipeline.yml) with TelDrive archive-before-delete.

# বাংলা মন্তব্য — রিটেনশন নীতি (Pipeline Log Cleanup Spec):
# ১. success (সবুজ, non-schedule) রান: কখনো মোছা হয় না।
# ২. failure / timed_out / startup_failure রান: ২ দিন পর মোছা হয়।
# ৩. Nightly / `schedule` ইভেন্টের রান (যেকোনো conclusion): ২ দিন পর মোছা হয়।
# ৪. বাকি সব (cancelled, skipped, neutral, stale, action_required): সর্বশেষ ১০টি রেখে বাকি সব তাৎক্ষণিক মোছা।
# ৫. মোছার আগে প্রতিটি রানের লগ-জিপ TelDrive-এ আপলোড; আপলোড নিশ্চিত না হলে ঐ রান মোছা হয় না (fail-closed)।
#    লগ আগেই মেয়াদোত্তীর্ণ (HTTP 404/410) হলে আর্কাইভের কিছু নেই — মোছা নিরাপদ।
# ৬. Protected workflows (deploy-rollback, db-backup — এদের artifact-ই ব্যাকআপ) কখনো মোছা হয় না;
#    শুধু completed রান বিবেচিত হয়; প্রতি রানে সর্বোচ্চ --max-deletions।
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops"))
import teldrive_upload

API = "https://api.github.com"
KEEP_OTHER_DEFAULT = 10
BUNDLE_BYTES = 40 * 1024 * 1024
FAILURE_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})
OTHER_STATUSES = ("cancelled", "skipped", "neutral", "stale", "action_required")
DEFAULT_PROTECTED_WORKFLOWS: set[str] = {
    "deploy-rollback.yml",
    "db-backup.yml",
    "08-production-preflight.yml",
    "09-post-deploy-smoke.yml",
    "ci-deploy-production.yml",
    "audit-release.yml",
}


def get_github_token() -> str:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        return token
    try:
        res = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True)
        return res.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def parse_iso_datetime(dt_str: str) -> datetime:
    return datetime.fromisoformat(dt_str).astimezone(UTC)


def classify_run(
    run: dict[str, Any],
    now: datetime,
    failure_days: int = 2,
    schedule_days: int = 2,
    protected_workflows: set[str] | None = None,
) -> tuple[str, str]:
    """Returns (verdict, reason); verdict ∈ {"keep", "delete", "other"} ("other" = keep-newest-N pool)."""
    protected = DEFAULT_PROTECTED_WORKFLOWS if protected_workflows is None else protected_workflows
    if run.get("status") != "completed":
        return "keep", f"status '{run.get('status')}' is not completed"
    workflow_file = str(run.get("path") or "").split("/")[-1].split("@")[0]
    if workflow_file in protected or str(run.get("name") or "") in protected:
        return "keep", f"protected workflow '{workflow_file or run.get('name')}'"
    created_raw = run.get("created_at") or run.get("run_started_at")
    if not created_raw:
        return "keep", "missing created_at"
    age = now - parse_iso_datetime(str(created_raw))
    event = str(run.get("event") or "")
    conclusion = str(run.get("conclusion") or "")
    if event == "schedule":
        if age >= timedelta(days=schedule_days):
            return "delete", f"schedule run older than {schedule_days}d (conclusion={conclusion})"
        return "keep", f"schedule run younger than {schedule_days}d"
    if conclusion == "success":
        return "keep", "success runs are retained"
    if conclusion in FAILURE_CONCLUSIONS:
        if age >= timedelta(days=failure_days):
            return "delete", f"{conclusion} run older than {failure_days}d"
        return "keep", f"{conclusion} run younger than {failure_days}d"
    return "other", f"{conclusion or 'no-conclusion'} run"


def select_deletions(
    runs: list[dict[str, Any]],
    now: datetime,
    keep_other: int = KEEP_OTHER_DEFAULT,
    failure_days: int = 2,
    schedule_days: int = 2,
    protected_workflows: set[str] | None = None,
) -> list[tuple[dict[str, Any], str]]:
    """বাংলা: ডুপ্লিকেট-মুক্ত; 'other' পুলে নতুনতম keep_other রেখে বাকি তাৎক্ষণিক মোছার তালিকায়।"""
    seen: set[int] = set()
    doomed: list[tuple[dict[str, Any], str]] = []
    others: list[dict[str, Any]] = []
    for run in runs:
        run_id = int(run["id"])
        if run_id in seen:
            continue
        seen.add(run_id)
        verdict, reason = classify_run(run, now, failure_days, schedule_days, protected_workflows)
        if verdict == "delete":
            doomed.append((run, reason))
        elif verdict == "other":
            others.append(run)
    others.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    for run in others[keep_other:]:
        doomed.append((run, f"{run.get('conclusion') or 'other'} run beyond newest {keep_other} — immediate"))
    return doomed


def _request(url: str, token: str, method: str = "GET") -> urllib.request.Request:
    return urllib.request.Request(
        url,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "SupremeAI-Pipeline-Log-Cleanup",
        },
    )


def fetch_runs(repo: str, token: str, query: str, max_pages: int = 3) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    for page in range(1, max_pages + 1):
        url = f"{API}/repos/{repo}/actions/runs?{query}&per_page=100&page={page}"
        try:
            with urllib.request.urlopen(_request(url, token), timeout=30) as resp:
                batch = json.loads(resp.read().decode("utf-8")).get("workflow_runs", [])
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            print(f"::warning::runs query '{query}' page {page} failed: {exc}", file=sys.stderr)
            break
        runs.extend(batch)
        if len(batch) < 100:
            break
    return runs


def run_queries(now: datetime, mode: str, failure_days: int, schedule_days: int) -> list[str]:
    """বাংলা: push-এ শুধু তাৎক্ষণিক পুল; schedule/manual-এ বয়স-ভিত্তিক কোয়েরিও (created:<cutoff)।"""
    queries = [f"status={status}" for status in OTHER_STATUSES]
    if mode == "full":
        f_cut = (now - timedelta(days=failure_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        s_cut = (now - timedelta(days=schedule_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        queries += [f"status={c}&created=<{f_cut}" for c in sorted(FAILURE_CONCLUSIONS)]
        queries.append(f"event=schedule&status=completed&created=<{s_cut}")
    return queries


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def download_run_logs(repo: str, run_id: int, token: str) -> bytes | None:
    """Log zip bytes; None = logs already gone (404/410). Raises on other failures (fail-closed)."""
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(_request(f"{API}/repos/{repo}/actions/runs/{run_id}/logs", token), timeout=60) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            return None
        location = exc.headers.get("Location") if exc.code in (301, 302, 303, 307, 308) else None
        if not location:
            raise
    # বাংলা: সাইনড blob URL-এ Authorization হেডার পাঠানো যাবে না।
    with urllib.request.urlopen(location, timeout=120) as resp:
        return resp.read()


def archive_runs(
    repo: str,
    token: str,
    doomed: list[tuple[dict[str, Any], str]],
    *,
    downloader: Any = download_run_logs,
    uploader: Any = teldrive_upload.upload_bytes,
    bundle_bytes: int = BUNDLE_BYTES,
) -> set[int]:
    """Uploads log zips to TelDrive in tar.gz bundles; returns run ids that are safe to delete."""
    safe: set[int] = set()
    pending: list[tuple[int, str, bytes]] = []

    def flush() -> None:
        if not pending:
            return
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            manifest = []
            for run_id, meta, blob in pending:
                info = tarfile.TarInfo(f"run-{run_id}.zip")
                info.size = len(blob)
                tar.addfile(info, io.BytesIO(blob))
                manifest.append(json.loads(meta))
            data = json.dumps(manifest, ensure_ascii=False, indent=1).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        ids = [rid for rid, _, _ in pending]
        name = f"{repo.split('/')[-1]}-ci-logs-{min(ids)}-{max(ids)}.tar.gz"
        try:
            uploader(buf.getvalue(), name, f"CI logs {repo} runs={len(ids)}")
        except teldrive_upload.TelDriveError as exc:
            print(f"::warning::TelDrive upload failed for {len(ids)} runs — not deleting them: {exc}")
        else:
            safe.update(ids)
        pending.clear()

    size = 0
    for run, reason in doomed:
        run_id = int(run["id"])
        try:
            blob = downloader(repo, run_id, token)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"::warning::log download failed for run {run_id} — kept: {exc}")
            continue
        if blob is None:
            safe.add(run_id)
            continue
        meta = json.dumps(
            {
                "id": run_id,
                "name": run.get("name"),
                "event": run.get("event"),
                "conclusion": run.get("conclusion"),
                "branch": run.get("head_branch"),
                "sha": run.get("head_sha"),
                "created_at": run.get("created_at"),
                "reason": reason,
            }
        )
        pending.append((run_id, meta, blob))
        size += len(blob)
        if size >= bundle_bytes:
            flush()
            size = 0
    flush()
    return safe


def delete_single_run(repo: str, run_id: int, token: str) -> bool:
    try:
        with urllib.request.urlopen(_request(f"{API}/repos/{repo}/actions/runs/{run_id}", token, "DELETE"), timeout=20) as resp:
            return resp.status in (200, 204)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return True
        print(f"::warning::Failed to delete run {run_id}: HTTP {exc.code}", file=sys.stderr)
        return False
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"::warning::Failed to delete run {run_id}: {exc}", file=sys.stderr)
        return False


def purge_workflow_runs(
    repo: str,
    token: str,
    *,
    mode: str = "full",
    failure_days: int = 2,
    schedule_days: int = 2,
    keep_other: int = KEEP_OTHER_DEFAULT,
    max_deletions: int = 200,
    archive: str = "teldrive",
    dry_run: bool = False,
    runs_override: list[dict[str, Any]] | None = None,
    archiver: Any = archive_runs,
    deleter: Any = delete_single_run,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    if runs_override is not None:
        runs = runs_override
    else:
        runs = []
        for query in run_queries(now, mode, failure_days, schedule_days):
            runs.extend(fetch_runs(repo, token, query))
    doomed = select_deletions(runs, now, keep_other, failure_days, schedule_days)[:max_deletions]
    summary: dict[str, Any] = {
        "mode": mode,
        "scanned": len({int(r["id"]) for r in runs}),
        "eligible": len(doomed),
        "archived_or_expired": 0,
        "deleted": 0,
        "errors": 0,
        "dry_run": dry_run,
    }
    if dry_run:
        for run, reason in doomed:
            print(f"[DRY-RUN] would archive+delete #{run['id']} ({run.get('name')} @ {run.get('head_branch')}) — {reason}")
        return summary
    if archive == "teldrive":
        if doomed and not teldrive_upload.is_configured():
            print("::error::TelDrive not configured — refusing to delete logs without a backup (fail-closed).")
            summary["errors"] = len(doomed)
            return summary
        safe = archiver(repo, token, doomed)
    else:
        safe = {int(run["id"]) for run, _ in doomed}
    summary["archived_or_expired"] = len(safe)
    for run, reason in doomed:
        if int(run["id"]) not in safe:
            continue
        if deleter(repo, int(run["id"]), token):
            summary["deleted"] += 1
            print(f"🗑️ Deleted #{run['id']} ({run.get('name')} @ {run.get('head_branch')}) — {reason}")
        else:
            summary["errors"] += 1
    return summary


def write_step_summary(summary: dict[str, Any], summary_file: str | None = None) -> None:
    target = summary_file or os.environ.get("GITHUB_STEP_SUMMARY")
    if not target:
        return
    rows = "\n".join(f"| {key} | `{value}` |" for key, value in summary.items())
    with open(target, "a", encoding="utf-8") as stream:
        stream.write(
            "### 🧹 Pipeline Log Cleanup (TelDrive archive → delete)\n\n| Metric | Value |\n| :--- | :--- |\n"
            f"{rows}\n\n> success রান সংরক্ষিত; failure/schedule ২ দিন; বাকি সব সর্বশেষ {KEEP_OTHER_DEFAULT}টি রেখে তাৎক্ষণিক।\n"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Pipeline log retention with TelDrive archive-before-delete")
    parser.add_argument("--repo", default=os.environ.get("GH_REPO") or os.environ.get("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
    parser.add_argument("--mode", choices=["full", "immediate"], default="full")
    parser.add_argument("--failure-days", "--min-age-days", type=int, default=2, dest="failure_days")
    parser.add_argument("--schedule-days", type=int, default=2)
    parser.add_argument("--keep-other", type=int, default=KEEP_OTHER_DEFAULT)
    parser.add_argument("--max-deletions", type=int, default=200)
    parser.add_argument("--archive", choices=["teldrive", "none"], default="teldrive")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--summary-file", default=None)
    args = parser.parse_args()
    token = get_github_token()
    if not token:
        print("[ERROR] GH_TOKEN or GITHUB_TOKEN (or gh auth login) is required.", file=sys.stderr)
        return 1
    summary = purge_workflow_runs(
        args.repo,
        token,
        mode=args.mode,
        failure_days=args.failure_days,
        schedule_days=args.schedule_days,
        keep_other=args.keep_other,
        max_deletions=args.max_deletions,
        archive=args.archive,
        dry_run=args.dry_run,
    )
    write_step_summary(summary, args.summary_file)
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
