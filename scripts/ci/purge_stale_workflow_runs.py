#!/usr/bin/env python3
"""
scripts/ci/purge_stale_workflow_runs.py
=======================================
Pipeline log retention (`cleanup-pipeline-logs` job in unified-pipeline.yml) with TelDrive archive-before-delete.

# বাংলা মন্তব্য — রিটেনশন নীতি (Pipeline Log Cleanup Spec):
# ১. success (সবুজ) রান — PR, main push, schedule সব ইভেন্টে: কখনো মোছা হয় না (মালিকের সিদ্ধান্ত #1372)।
# ২. failure / timed_out / startup_failure রান: ২ দিন পর মোছা হয়।
# ৩. Nightly / `schedule` ইভেন্টের অ-success রান: ২ দিন পর মোছা হয়।
# ৪. বাকি সব (cancelled, skipped, neutral, stale, action_required): সর্বশেষ ১০টি রেখে বাকি সব তাৎক্ষণিক মোছা।
# ৫. মোছার আগে প্রতিটি রানের লগ-জিপ TelDrive-এ আপলোড; আপলোড নিশ্চিত না হলে ঐ রান মোছা হয় না (fail-closed)।
#    লগ আগেই মেয়াদোত্তীর্ণ (HTTP 404/410) হলে আর্কাইভের কিছু নেই — মোছা নিরাপদ।
# ৬. push (immediate) মোডেও প্রতি রানে সর্বোচ্চ --aged-batch (ডিফল্ট ২৫) টি ২ দিনের পুরোনো failure রান
#    মোছা হয় — অনিয়মিত nightly cron-এর ওপর নির্ভর না করে ৫৪৮-রানের backlog ধীরে ধীরে খালি করতে (#1372)।
# ৭. Protected workflows (db-backup — এর artifact-ই ব্যাকআপ) কখনো মোছা হয় না; rollback lane
#    (এখন unified-pipeline-এ; আগে deploy-rollback.yml)-এর কোনো artifact নেই — success থাকে,
#    failure অন্যদের মতো ২ দিন পর (#1472)।
# ৮. Noise workflow (cross-repo issue relay — প্রতি issue/label/comment-এ একটি run, লগ মূল্যহীন):
#    success রান ১ ঘণ্টা পর archive ছাড়াই মোছা হয়, নিজস্ব budget-এ (মালিকের সিদ্ধান্ত #1472)।
#    শুধু completed রান বিবেচিত হয়; প্রতি রানে সর্বোচ্চ --max-deletions।
# ৯. --noise-only (PR ইভেন্টের হালকা lane): শুধু ৮ নম্বর — অন্য কোনো রান fetch/archive/মোছা হয় না।
#    আলাদা hourly cron নয়; প্রতিটি PR রানেই relay noise পরিষ্কার হয় (মালিকের সিদ্ধান্ত)।
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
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
AGED_BATCH_DEFAULT = 25
BUNDLE_BYTES = 40 * 1024 * 1024
FAILURE_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})
OTHER_STATUSES = ("cancelled", "skipped", "neutral", "stale", "action_required")
DEFAULT_PROTECTED_WORKFLOWS: set[str] = {
    "db-backup.yml",
    "08-production-preflight.yml",
    "09-post-deploy-smoke.yml",
    "ci-deploy-production.yml",
    "audit-release.yml",
}
# বাংলা (#1472): শুধু event relay — success লগে কোনো তথ্য নেই; ১ ঘণ্টা পর archive ছাড়া মোছা।
NOISE_WORKFLOWS: frozenset[str] = frozenset({"cross-repo-issue-sync.yml"})
NOISE_HOURS_DEFAULT = 1
NOISE_MAX_DEFAULT = 500


def get_github_token() -> str:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        return token
    try:
        res = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True)  # nosec B607 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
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
    # বাংলা (#1372 মালিকের সিদ্ধান্ত): success লগ কোনো ইভেন্টেই মোছা হবে না — schedule-ও নয়।
    if conclusion == "success":
        return "keep", "success runs are retained"
    if event == "schedule":
        if age >= timedelta(days=schedule_days):
            return "delete", f"schedule run older than {schedule_days}d (conclusion={conclusion})"
        return "keep", f"schedule run younger than {schedule_days}d"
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
    max_aged: int | None = None,
) -> list[tuple[dict[str, Any], str]]:
    """বাংলা: ডুপ্লিকেট-মুক্ত; 'other' পুলে নতুনতম keep_other রেখে বাকি তাৎক্ষণিক মোছার তালিকায়।

    max_aged দিলে বয়স-ভিত্তিক (failure/schedule) মোছা সর্বোচ্চ ততটি — পুরোনোতম আগে (backlog drain)।
    """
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
    if max_aged is not None:
        doomed.sort(key=lambda item: str(item[0].get("created_at") or ""))
        doomed = doomed[: max(max_aged, 0)]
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
            with urllib.request.urlopen(_request(url, token), timeout=30) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
                batch = json.loads(resp.read().decode("utf-8")).get("workflow_runs", [])
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            # বাংলা (#1372): অসম্পূর্ণ listing-এ destructive plan বা মিথ্যা green নয়।
            print(f"::error::runs query '{query}' page {page} failed: {exc}", file=sys.stderr)
            raise
        runs.extend(batch)
        if len(batch) < 100:
            break
    return runs


def run_queries(now: datetime, mode: str, failure_days: int, schedule_days: int) -> list[str]:
    """বাংলা: push-এ তাৎক্ষণিক পুল + বয়স-পেরোনো failure (ছোট batch); schedule/manual-এ schedule কোয়েরিও।

    কোনো মোডেই success-এর কোয়েরি নেই — success লগ কখনো মোছার তালিকায় আসে না (#1372)।
    """
    queries = [f"status={status}" for status in OTHER_STATUSES]
    f_cut = (now - timedelta(days=failure_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    queries += [f"status={c}&created=<{f_cut}" for c in sorted(FAILURE_CONCLUSIONS)]
    if mode == "full":
        s_cut = (now - timedelta(days=schedule_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        queries.append(f"event=schedule&status=completed&created=<{s_cut}")
    return queries


def fetch_noise_runs(repo: str, token: str, now: datetime, hours: int, limit: int) -> list[dict[str, Any]]:
    """বাংলা: noise workflow-এর পুরোনো success রান (workflow endpoint; ফাইল না থাকলে খালি)।"""
    cut = (now - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    runs: list[dict[str, Any]] = []
    # বাংলা (২০২৬-১২-০৩ লাইভ প্রমাণ): GitHub-এর `status=success` filter-এর index কিছু রান বাদ দেয় —
    # public-এ filter দিয়ে ০টি, filter ছাড়া ৪৯টি পুরোনো success relay রান মিলেছিল; ফলে সেগুলো কখনো মোছা
    # হতো না। তাই status filter ছাড়া আনা হয়, success/completed বাছাই select_noise() নিজেই করে।
    for workflow in sorted(NOISE_WORKFLOWS):
        for page in range(1, max(1, (limit + 99) // 100) + 2):
            url = (f"{API}/repos/{repo}/actions/workflows/{workflow}/runs"
                   f"?created=<{cut}&per_page=100&page={page}")
            try:
                with urllib.request.urlopen(_request(url, token), timeout=30) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
                    batch = json.loads(resp.read().decode("utf-8")).get("workflow_runs", [])
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    break
                raise
            runs.extend(batch)
            if len(batch) < 100:
                break
    return select_noise(runs, now, hours)[:limit]


def select_noise(runs: list[dict[str, Any]], now: datetime, hours: int = NOISE_HOURS_DEFAULT) -> list[dict[str, Any]]:
    """বাংলা: শুধু noise workflow + completed + success + `hours`-এর বেশি পুরোনো — বাকি সব বাদ।"""
    picked, seen = [], set()
    for run in runs:
        workflow_file = str(run.get("path") or "").split("/")[-1].split("@")[0]
        created = run.get("created_at")
        if (int(run["id"]) in seen or workflow_file not in NOISE_WORKFLOWS or run.get("status") != "completed"
                or run.get("conclusion") != "success" or not created
                or now - parse_iso_datetime(str(created)) < timedelta(hours=hours)):
            continue
        seen.add(int(run["id"]))
        picked.append(run)
    return picked


def query_pages(query: str, mode: str) -> int:
    """বাংলা: push মোডে বয়স-ভিত্তিক কোয়েরির ১ পেজই যথেষ্ট (batch ছোট) — API খরচ কম রাখতে।"""
    return 1 if mode == "immediate" and "created=<" in query else 3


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
    with urllib.request.urlopen(location, timeout=120) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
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
        with urllib.request.urlopen(_request(f"{API}/repos/{repo}/actions/runs/{run_id}", token, "DELETE"), timeout=20) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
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
    aged_batch: int = AGED_BATCH_DEFAULT,
    archive: str = "teldrive",
    dry_run: bool = False,
    runs_override: list[dict[str, Any]] | None = None,
    archiver: Any = archive_runs,
    deleter: Any = delete_single_run,
    noise_hours: int = NOISE_HOURS_DEFAULT,
    noise_max: int = NOISE_MAX_DEFAULT,
    noise_override: list[dict[str, Any]] | None = None,
    noise_only: bool = False,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    if noise_override is not None:
        noise = select_noise(noise_override, now, noise_hours)[:noise_max]
    elif runs_override is not None or noise_max <= 0:
        noise = []  # বাংলা: offline/fixture রানে নেটওয়ার্ক নয়
    else:
        noise = fetch_noise_runs(repo, token, now, noise_hours, noise_max)
    if noise_only:
        runs = []  # বাংলা: PR lane — বাকি retention main push/nightly-র কাজ
    elif runs_override is not None:
        runs = runs_override
    else:
        runs = []
        for query in run_queries(now, mode, failure_days, schedule_days):
            runs.extend(fetch_runs(repo, token, query, max_pages=query_pages(query, mode)))
    max_aged = aged_batch if mode == "immediate" else None
    doomed = select_deletions(runs, now, keep_other, failure_days, schedule_days, max_aged=max_aged)[:max_deletions]
    summary: dict[str, Any] = {
        "mode": mode,
        "scanned": len({int(r["id"]) for r in runs}),
        "eligible": len(doomed),
        "archived_or_expired": 0,
        "deleted": 0,
        "errors": 0,
        "noise_eligible": len(noise),
        "noise_deleted": 0,
        "dry_run": dry_run,
        "noise_only": noise_only,
    }
    if dry_run:
        for run in noise:
            print(f"[DRY-RUN] would delete noise #{run['id']} ({run.get('name')}) — success relay run > {noise_hours}h")
        for run, reason in doomed:
            print(f"[DRY-RUN] would archive+delete #{run['id']} ({run.get('name')} @ {run.get('head_branch')}) — {reason}")
        return summary
    # বাংলা: noise লগ archive হয় না (মূল্যহীন) — TelDrive না থাকলেও এই lane চলে।
    for run in noise:
        if deleter(repo, int(run["id"]), token):
            summary["noise_deleted"] += 1
        else:
            summary["errors"] += 1
    if summary["noise_deleted"]:
        print(f"🗑️ Deleted {summary['noise_deleted']} noise relay run(s) older than {noise_hours}h (no archive)")
    if noise_only:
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
    # বাংলা: নিরাপদে রেখে দেওয়া unarchived রানও cleanup failure; success দাবি নয়।
    summary["errors"] += sum(int(run["id"]) not in safe for run, _ in doomed)
    for run, reason in doomed:
        if int(run["id"]) not in safe:
            continue
        if deleter(repo, int(run["id"]), token):
            summary["deleted"] += 1
            print(f"🗑️ Deleted #{run['id']} ({run.get('name')} @ {run.get('head_branch')}) — {reason}")
        else:
            summary["errors"] += 1
    return summary


def format_notice(summary: dict[str, Any]) -> str:
    """বাংলা: প্রতি রানে এক লাইনের ::notice — found/archived/deleted গণনা run-এর
    annotation-এই দেখা যায় (লগ API ছাড়াই; পুরোনো failure জমে থাকলে চোখে পড়ে)।"""
    level = "warning" if summary.get("errors") else "notice"
    return (
        f"::{level} title=Pipeline log cleanup::mode={summary.get('mode')}"
        f" scanned={summary.get('scanned', 0)} eligible={summary.get('eligible', 0)}"
        f" archived={summary.get('archived_or_expired', 0)} deleted={summary.get('deleted', 0)}"
        f" noise={summary.get('noise_deleted', 0)}/{summary.get('noise_eligible', 0)}"
        f" errors={summary.get('errors', 0)} dry_run={str(bool(summary.get('dry_run'))).lower()}"
    )


def write_step_summary(summary: dict[str, Any], summary_file: str | None = None) -> None:
    target = summary_file or os.environ.get("GITHUB_STEP_SUMMARY")
    if not target:
        return
    rows = "\n".join(f"| {key} | `{value}` |" for key, value in summary.items())
    with open(target, "a", encoding="utf-8") as stream:
        stream.write(
            "### 🧹 Pipeline Log Cleanup (TelDrive archive → delete)\n\n| Metric | Value |\n| :--- | :--- |\n"
            f"{rows}\n\n> cross-repo relay-এর success রান {NOISE_HOURS_DEFAULT} ঘণ্টা পর archive ছাড়া মোছা; বাকি success রান (PR/main/schedule) সংরক্ষিত; failure ও অ-success schedule ২ দিন (push-এ প্রতি রানে সর্বোচ্চ {AGED_BATCH_DEFAULT}টি); বাকি সব সর্বশেষ {KEEP_OTHER_DEFAULT}টি রেখে তাৎক্ষণিক।\n"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Pipeline log retention with TelDrive archive-before-delete")
    parser.add_argument("--repo", default=os.environ.get("GH_REPO") or os.environ.get("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
    parser.add_argument("--mode", choices=["full", "immediate"], default="full")
    parser.add_argument("--failure-days", "--min-age-days", type=int, default=2, dest="failure_days")
    parser.add_argument("--schedule-days", type=int, default=2)
    parser.add_argument("--keep-other", type=int, default=KEEP_OTHER_DEFAULT)
    parser.add_argument("--max-deletions", type=int, default=200)
    parser.add_argument("--aged-batch", type=int, default=AGED_BATCH_DEFAULT,
                        help="immediate (push) মোডে প্রতি রানে সর্বোচ্চ কতটি বয়স-পেরোনো failure রান মোছা হবে")
    parser.add_argument("--archive", choices=["teldrive", "none"], default="teldrive")
    parser.add_argument("--noise-hours", type=int, default=NOISE_HOURS_DEFAULT,
                        help="noise workflow (cross-repo relay)-এর success রান কত ঘণ্টা পর মোছা হবে")
    parser.add_argument("--noise-max", type=int, default=NOISE_MAX_DEFAULT,
                        help="প্রতি রানে সর্বোচ্চ কতটি noise রান মোছা হবে (0 = বন্ধ)")
    parser.add_argument("--noise-only", action="store_true",
                        help="শুধু noise lane (relay success > --noise-hours) — PR ইভেন্টের হালকা cleanup")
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
        aged_batch=args.aged_batch,
        archive=args.archive,
        dry_run=args.dry_run,
        noise_hours=args.noise_hours,
        noise_max=args.noise_max,
        noise_only=args.noise_only,
    )
    write_step_summary(summary, args.summary_file)
    print(format_notice(summary))
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
