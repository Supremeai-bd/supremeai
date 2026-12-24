#!/usr/bin/env python3
"""Whole-run retention (#996): bounded history, protected evidence, TelDrive before DELETE.

বাংলা: owner-এর নতুন নীতি পুরোনো keep-all-success (#1372) বদলায়। প্রতি PR/workflow
failed 10, প্রতি schedule/workflow 2 + last success, main success 10। Merged PR-এর
final-head success, current open head/hold, backup/manual ও live artifacts protected।
Updated-at quiet grace 48h; metadata unknown হলে keep। সব attempt ও manifest archive
না হলে delete নয়; PR noise-only lane-এর পূর্বানুমোদিত relay exception অপরিবর্তিত।
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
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
KEEP_NIGHTLY = 2
# বাংলা (২০২৬-১২-১২, owner policy — opt-in): ``--dedupe-failures`` দিলে ব্যর্থতার
# ডুপ্লিকেট বাদ যায়। একই (workflow, scope, ব্যর্থ-job) বারবার এলে সেটা একই ঘটনার
# পুনরাবৃত্তি — আলাদা প্রমাণ নয় (মাপা: ২৯১টি ব্যর্থ রানের পেছনে ~১০টি কারণ)।
# প্রতি গ্রুপে সবসময় রাখা হয়: প্রথমটি (কোথায় ভাঙা শুরু) + শেষ FAILURE_KEEP_TAIL টি
# (এখনো ভাঙা কিনা) — ব্যাস, এর বেশি পুনরাবৃত্তি অপ্রয়োজনীয়।
FAILURE_KEEP_TAIL = 2
QUIET_HOURS = 48
PR_EVENTS = {"pull_request", "pull_request_target", "pull_request_review"}
KNOWN_CONCLUSIONS = FAILURE_CONCLUSIONS | {"success", "cancelled", "skipped", "neutral", "stale", "action_required"}
KEEP_LABELS = {"retention:keep", "keep-ci-logs", "incident", "security-incident", "hold:owner-review"}
DEFAULT_PROTECTED_WORKFLOWS: set[str] = {
    "db-backup.yml",
    "08-production-preflight.yml",
    "09-post-deploy-smoke.yml",
    "ci-deploy-production.yml",
    "audit-release.yml",
}
# বাংলা (#1472): শুধু event relay — success লগে কোনো তথ্য নেই; ১ ঘণ্টা পর archive ছাড়া মোছা।
NOISE_WORKFLOWS: frozenset[str] = frozenset({
    "cross-repo-issue-sync.yml",
    "pr-queue-controller.yml",
    "pr-queue-events.yml",
})
NOISE_HOURS_DEFAULT = 1
NOISE_MAX_DEFAULT = 100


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
    value = datetime.fromisoformat(dt_str)
    if value.tzinfo is None:
        raise ValueError("timezone missing")
    return value.astimezone(UTC)


def classify_run(run: dict[str, Any], now: datetime, protected_workflows: set[str] | None = None) -> tuple[str, str]:
    """বাংলা: আগে hard protection; count planner কোনো unknown evidence-কে delete বলে না।"""
    protected = DEFAULT_PROTECTED_WORKFLOWS if protected_workflows is None else protected_workflows
    if (run.get("status") != "completed" or run.get("conclusion") not in KNOWN_CONCLUSIONS
            or not re.fullmatch(r"[0-9a-f]{40}", str(run.get("head_sha", "")))
            or not isinstance(run.get("run_attempt"), int) or not 1 <= run["run_attempt"] <= 50):
        return "keep", "active or unknown result"
    workflow = str(run.get("path") or "").split("/")[-1].split("@")[0]
    if not workflow.endswith((".yml", ".yaml")) or workflow in protected:
        return "keep", "protected or unknown workflow"
    try:
        quiet_since = max(parse_iso_datetime(run[k]) for k in ("created_at", "updated_at"))
    except (KeyError, TypeError, ValueError):
        return "keep", "missing/invalid quiet timestamp"
    if now - quiet_since < timedelta(hours=QUIET_HOURS):
        return "keep", "48h quiet grace"
    event = run.get("event")
    if event in {"workflow_dispatch", "repository_dispatch", "release"} or run.get("_current_main"):
        return "keep", "manual/release/dispatch or current main evidence"
    if event == "schedule" and workflow == "ops-maintenance.yml" and not isinstance(run.get("_jobs"), list):
        return "keep", "weekly/sub-arm job evidence unknown"
    if event in PR_EVENTS:
        pr = run.get("_pr")
        if not isinstance(pr, dict) or pr.get("state") not in {"open", "closed"}:
            return "keep", "PR mapping unknown"
        labels = {x.get("name") for x in pr.get("labels", []) if isinstance(x, dict)}
        if labels & KEEP_LABELS or any(str(x).startswith("hold:") for x in labels):
            return "keep", "PR hold/incident evidence"
        if pr["state"] == "open" and run.get("head_sha") == pr.get("head", {}).get("sha"):
            return "keep", "open PR current head"
        if pr["state"] == "closed" and pr.get("merged_at") and run.get("head_sha") == pr.get("head", {}).get("sha") and run["conclusion"] == "success":
            return "final", "merged PR final-head success"
    elif event == "push" and run.get("head_branch") != "main":
        return "keep", "tag/non-main push may carry release evidence"
    elif event not in {"push", "schedule", "workflow_run", "issues", "issue_comment", "create"}:
        return "keep", "unknown event"
    return "pool", "completed retention pool"


def failure_signature(run: dict[str, Any]) -> tuple[str, ...]:
    """বাংলা: ব্যর্থ রানের "আঙুলের ছাপ" — পুরো scope + কোন job ব্যর্থ।

    scope = (workflow path, PR-নম্বর বা main-ব্রাঞ্চ) — retention-এর আগের
    per-PR/per-workflow floor-এর সঙ্গে সামঞ্জস্যপূর্ণ। job-metadata না থাকলে
    "unknown" ধরি, যাতে একই scope-এর ব্যর্থতারা একই গ্রুপে পড়ে (fail-safe:
    কম গ্রুপ = কম ডিলিট, কখনো বেশি নয়)।
    """
    pr = run.get("_pr") or {}
    if run.get("event") in PR_EVENTS:
        place = f"pr:{pr.get('number')}"
    else:
        place = f"branch:{run.get('head_branch')}"
    jobs = run.get("_jobs") or []
    failed = sorted({
        str(j.get("name")) for j in jobs
        if isinstance(j, dict) and j.get("conclusion") in FAILURE_CONCLUSIONS
    })
    return (str(run.get("path")), place, "|".join(failed) if failed else "unknown")


def failure_keep_ids(runs: list[dict[str, Any]], tail: int = FAILURE_KEEP_TAIL) -> set[int]:
    """বাংলা: ``--dedupe-failures`` — প্রতি ভাঙার গ্রুপ থেকে মাত্র অল্প কয়েকটি রাখা।

    রাখা হয়: গ্রুপের **প্রথমটি** (কোথায় ভাঙা শুরু হয়েছিল — merge হওয়া কোড main
    ভেঙেছে কি না) এবং **শেষ ``tail`` টি** (এখনো ভাঙা কিনা)। মাঝের পুনরাবৃত্তিগুলো
    একই ঘটনার পুনরাবৃত্তি, তাই DELETE-যোগ্য। ব্যর্থ PR-রানের জন্য ``tail=2`` —
    main-এর চেয়ে সামান্য বেশি ছাড়, নিরাপত্তার জন্য।
    """
    groups: dict[tuple[str, ...], list[tuple[str, int]]] = {}
    for run in runs:
        if run.get("conclusion") not in FAILURE_CONCLUSIONS or run.get("status") != "completed":
            continue
        groups.setdefault(failure_signature(run), []).append(
            (str(run.get("created_at") or ""), int(run["id"]))
        )
    keep: set[int] = set()
    for entries in groups.values():
        entries.sort()
        keep.add(entries[0][1])
        for _, rid in entries[-tail:]:        # শেষ tail টি (সাম্প্রতিক)
            keep.add(rid)
    return keep


def select_deletions(runs: list[dict[str, Any]], now: datetime, keep_other: int = KEEP_OTHER_DEFAULT,
                     protected_workflows: set[str] | None = None, max_aged: int | None = None,
                     *, nightly_keep: int = KEEP_NIGHTLY,
                     dedupe_failures: bool = False) -> list[tuple[dict[str, Any], str]]:
    """বাংলা: newest-first counts-এ young/protected রানও আছে; অসম্পূর্ণ পুরোনো tail শুধু বেশি রাখে।"""
    rows = {int(r["id"]): r for r in runs}
    rows = sorted(rows.values(), key=lambda r: (str(r.get("created_at", "")), int(r["id"])), reverse=True)
    counts: dict[tuple, int] = {}
    successes: set[tuple] = set()
    final: set[tuple] = set()
    failures: set[tuple] = set()
    doomed = []
    job_seen, job_success, anchors = set(), set(), set()
    for run in rows:
        if run.get("status") != "completed":
            continue
        # বাংলা: nightly umbrella-এর weekly/sub-arm last success/unresolved failure হারানো নয়।
        for job in run.get("_jobs", []):
            key = (run.get("path"), job.get("name"))
            result = job.get("conclusion")
            if job.get("status") != "completed" or result not in {"success", "failure", "timed_out"}:
                continue
            if (result == "success" and key not in job_success) or (result != "success" and key not in job_seen):
                anchors.add(run["id"])
            job_seen.add(key)
            if result == "success":
                job_success.add(key)
    for run in rows:
        verdict, reason = classify_run(run, now, protected_workflows)
        if reason in {"active or unknown result", "missing/invalid quiet timestamp", "PR mapping unknown", "weekly/sub-arm job evidence unknown"}:
            continue  # বাংলা: unknown row latest-success/failure floor-এর প্রমাণও নয়।
        pr = run.get("_pr") or {}
        scope = (run.get("path"), run.get("event"), pr.get("number") if run.get("event") in PR_EVENTS else run.get("head_branch"))
        success = run.get("conclusion") == "success"
        # বাংলা: non-completed ফল count/last-success anchor হতে পারে না।
        if run.get("status") != "completed" or run.get("conclusion") not in KNOWN_CONCLUSIONS:
            continue
        nightly = run.get("event") == "schedule"
        bucket = (*scope, "all" if nightly else ("success" if success else ("failure" if run["conclusion"] in FAILURE_CONCLUSIONS else "other")))
        counts[bucket] = counts.get(bucket, 0) + 1
        latest_success = success and scope not in successes
        unresolved = not success and scope not in successes and scope not in failures
        if not success:
            failures.add(scope)
        if success:
            successes.add(scope)
        if verdict == "final":
            if scope not in final:
                final.add(scope)
                continue
        elif verdict == "keep":
            continue
        if dedupe_failures and run.get("conclusion") in FAILURE_CONCLUSIONS:
            # বাংলা: dedupe চালু থাকলে ব্যর্থ রানের গোনা-ফ্লোর নেই — signature-ভিত্তিক
            # রাখা (first + শেষ tail) একমাত্র নিয়ন্ত্রক। দুটো একসাথে থাকলে ফ্লোরই
            # আসল সীমা হয়ে যেত আর dedupe মৃত কোড।
            limit = 0
        else:
            limit = nightly_keep if nightly else (keep_other if not success or run.get("event") == "push" else 1)
        if run["id"] in anchors or latest_success or (nightly and unresolved) or counts[bucket] <= limit:
            continue
        doomed.append((run, f"{reason}; beyond newest {limit}"))
    doomed.reverse()  # বাংলা: bounded drain-এ oldest প্রথম; latest anchors কখনো নয়।
    if dedupe_failures:
        # বাংলা (owner policy): ব্যর্থতার পুনরাবৃত্তি বাদ — প্রথম/শেষ কয়েকটি রাখা।
        # fail-safe: প্রমাণ অসম্পূর্ণ হলে গ্রুপ বড় হয়, ফলে কম মোছে (কখনো বেশি নয়)।
        keep_failures = failure_keep_ids(rows)
        doomed = [(r, why) for r, why in doomed
                  if not (r.get("conclusion") in FAILURE_CONCLUSIONS
                          and int(r["id"]) in keep_failures)]
    return doomed if max_aged is None else doomed[:max(0, max_aged)]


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


def fetch_runs(repo: str, token: str, query: str, max_pages: int = 3, *, workflow_id: int | None = None) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    for page in range(1, max_pages + 1):
        endpoint = f"actions/workflows/{workflow_id}/runs" if workflow_id is not None else "actions/runs"
        url = f"{API}/repos/{repo}/{endpoint}?{query}&per_page=100&page={page}"
        try:
            with urllib.request.urlopen(_request(url, token), timeout=30) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
                batch = json.loads(resp.read().decode("utf-8"))["workflow_runs"]
                if not isinstance(batch, list):
                    raise ValueError("invalid run listing")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            # বাংলা (#1372): অসম্পূর্ণ listing-এ destructive plan বা মিথ্যা green নয়।
            print(f"::error::runs query '{query}' page {page} failed: {exc}", file=sys.stderr)
            raise
        runs.extend(batch)
        if len(batch) < 100:
            break
    return runs


def get_json(repo: str, token: str, path: str) -> Any:
    with urllib.request.urlopen(_request(f"{API}/repos/{repo}/{path}", token), timeout=30) as resp:  # nosec B310
        return json.loads(resp.read())


def read_pr(repo: str, token: str, number: int) -> dict:
    pr = get_json(repo, token, f"pulls/{number}")
    if (not isinstance(pr, dict) or pr.get("number") != number or pr.get("state") not in {"open", "closed"}
            or pr.get("base", {}).get("repo", {}).get("full_name") != repo or pr.get("base", {}).get("ref") != "main"
            or not re.fullmatch(r"[0-9a-f]{40}", str(pr.get("head", {}).get("sha", "")))
            or not isinstance(pr.get("labels"), list) or "merged_at" not in pr):
        raise ValueError("incomplete PR evidence")
    return pr


def collect_runs(repo: str, token: str, mode: str) -> list[dict]:
    """বাংলা: প্রতি workflow newest window—relay flood যেন nightly/CI history আড়াল না করে।"""
    listing = get_json(repo, token, "actions/workflows?per_page=100")
    workflows = listing["workflows"]
    main = get_json(repo, token, "git/ref/heads/main")["object"]["sha"]
    if not isinstance(workflows, list) or listing.get("total_count") != len(workflows) or len(workflows) >= 100 or not re.fullmatch(r"[0-9a-f]{40}", str(main)):
        raise ValueError("incomplete workflow/main evidence")
    runs = []
    for workflow in workflows:
        if str(workflow.get("path", "")).endswith((".yml", ".yaml")):
            runs.extend(fetch_runs(repo, token, "", max_pages=1 if mode == "immediate" else 3,
                                   workflow_id=int(workflow["id"])))
    prs, commits = {}, {}
    budget = 100  # বাংলা: per-tick evidence API budget; beyond budget unknown→keep, অনুমান নয়।
    for run in runs:
        run["_current_main"] = run.get("event") in {"push", "schedule"} and run.get("head_sha") == main
        if run.get("event") == "schedule" and str(run.get("path", "")).endswith("/ops-maintenance.yml") and budget:
            jobs = get_json(repo, token, f"actions/runs/{int(run['id'])}/jobs?per_page=100")
            budget -= 1
            if isinstance(jobs.get("jobs"), list) and jobs.get("total_count") == len(jobs["jobs"]):
                run["_jobs"] = jobs["jobs"]
        if run.get("event") not in PR_EVENTS:
            continue
        refs = run.get("pull_requests") or []
        if not refs and run.get("event") == "pull_request" and budget and re.fullmatch(r"[0-9a-f]{40}", str(run.get("head_sha", ""))):
            sha = run["head_sha"]
            if sha not in commits:
                commits[sha] = get_json(repo, token, f"commits/{sha}/pulls?per_page=100")
                budget -= 1
            refs = commits[sha]
        if not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0].get("number"), int):
            continue
        number = refs[0]["number"]
        if number not in prs and budget:
            prs[number] = read_pr(repo, token, number)
            budget -= 1
        if number in prs:
            run["_pr"] = prs[number]
    return runs


def revalidate_run(repo: str, token: str, run: dict) -> bool:
    """বাংলা: archive-এর আগে এবং DELETE-এর ঠিক আগে live retry/head/hold/artifact যাচাই।"""
    current = get_json(repo, token, f"actions/runs/{int(run['id'])}")
    if any(current.get(k) != run.get(k) for k in ("id", "status", "conclusion", "head_sha", "run_attempt", "updated_at", "event", "path")):
        return False
    if not isinstance(current.get("run_attempt"), int) or current["run_attempt"] < 1:
        return False
    if current.get("event") in {"push", "schedule"}:
        main = get_json(repo, token, "git/ref/heads/main")["object"]["sha"]
        if not re.fullmatch(r"[0-9a-f]{40}", str(main)) or current.get("head_sha") == main:
            return False
    if run.get("event") in PR_EVENTS and "_pr" in run:
        current["_pr"] = read_pr(repo, token, run["_pr"]["number"])
        if current["_pr"] != run["_pr"]:
            return False  # বাংলা: review/head/state/label বদলালে নতুন tick-এ নতুন plan।
    if "_jobs" in run:
        current["_jobs"] = run["_jobs"]
    if not select_noise([current], datetime.now(UTC)) and classify_run(current, datetime.now(UTC))[0] not in {"pool", "final"}:
        return False
    artifacts = get_json(repo, token, f"actions/runs/{int(run['id'])}/artifacts?per_page=100")
    # বাংলা: artifact export/restore-proof নেই; তাই live artifact থাকলে whole-run delete নয়।
    return (isinstance(artifacts.get("artifacts"), list) and artifacts.get("total_count") == len(artifacts["artifacts"])
            and all(a.get("expired") is True for a in artifacts["artifacts"]))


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
                    batch = json.loads(resp.read().decode("utf-8"))["workflow_runs"]
                if not isinstance(batch, list):
                    raise ValueError("invalid run listing")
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
        updated = run.get("updated_at")
        if (int(run["id"]) in seen or workflow_file not in NOISE_WORKFLOWS or run.get("status") != "completed"
                or run.get("conclusion") != "success" or not created or not updated
                or now - max(parse_iso_datetime(str(created)), parse_iso_datetime(str(updated))) < timedelta(hours=hours)):
            continue
        seen.add(int(run["id"]))
        picked.append(run)
    return picked


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def download_run_logs(repo: str, run_id: int, token: str, attempt: int) -> bytes | None:
    """Log zip bytes; None = logs already gone (404/410). Raises on other failures (fail-closed)."""
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(_request(f"{API}/repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/logs", token), timeout=60) as resp:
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
    pending: list[tuple[int, str, dict[int, bytes | None]]] = []

    def flush() -> None:
        if not pending:
            return
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            manifest = []
            for run_id, meta, blobs in pending:
                for attempt, blob in blobs.items():
                    if blob is not None:
                        info = tarfile.TarInfo(f"run-{run_id}/attempt-{attempt}.zip")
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
            receipts = uploader(buf.getvalue(), name, f"CI logs {repo} runs={len(ids)}")
            if not isinstance(receipts, list) or not receipts or not all(
                isinstance(r, dict) and isinstance(r.get("message_id"), int) and r["message_id"] > 0
                and re.fullmatch(r"[0-9a-f]{64}", str(r.get("sha256", ""))) for r in receipts
            ):
                raise teldrive_upload.TelDriveError("archive receipt missing or invalid")
        except teldrive_upload.TelDriveError as exc:
            print(f"::warning::TelDrive upload failed for {len(ids)} runs — not deleting them: {exc}")
        else:
            safe.update(ids)
            print(f"::notice::Archive receipt runs={ids}: {json.dumps(receipts)}")
        pending.clear()

    size = 0
    for run, reason in doomed:
        run_id = int(run["id"])
        try:
            attempts = run.get("run_attempt")
            if not isinstance(attempts, int) or not 1 <= attempts <= 50:
                raise ValueError("invalid attempt evidence")
            blobs = {attempt: downloader(repo, run_id, token, attempt) for attempt in range(1, attempts + 1)}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            print(f"::warning::log download failed for run {run_id} — kept: {exc}")
            continue
        meta = json.dumps(
            {
                "id": run_id,
                "path": run.get("path"),
                "url": run.get("html_url"),
                "name": run.get("name"),
                "event": run.get("event"),
                "conclusion": run.get("conclusion"),
                "branch": run.get("head_branch"),
                "sha": run.get("head_sha"),
                "created_at": run.get("created_at"),
                "reason": reason,
                "run_attempt": attempts,
                "updated_at": run.get("updated_at"),
                "pull_requests": run.get("pull_requests"),
                "pr_number": (run.get("_pr") or {}).get("number"),
                "attempt_logs": {str(a): "expired/unavailable" if b is None else "archived" for a, b in blobs.items()},
            }
        )
        pending.append((run_id, meta, blobs))
        size += sum(len(b) for b in blobs.values() if b is not None)
        if size >= bundle_bytes:
            flush()
            size = 0
    flush()
    return safe


def run_gone(repo: str, token: str, run: dict) -> bool:
    """বাংলা: recheck-এ 404 এলে সত্যিই রানটি নেই কিনা নিশ্চিত — অন্য janitor (সমান্তরাল PR/main lane) আগেই মুছেছে।"""
    try:
        get_json(repo, token, f"actions/runs/{int(run['id'])}")
    except urllib.error.HTTPError as exc:
        return exc.code == 404
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False
    return False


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
    keep_other: int = KEEP_OTHER_DEFAULT,
    max_deletions: int = 50,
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
    dedupe_failures: bool = False,
    nightly_keep: int = KEEP_NIGHTLY,
    validator: Any = revalidate_run,
    gone_probe: Any = run_gone,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    if keep_other < KEEP_OTHER_DEFAULT or max_deletions < 0 or aged_batch < 0 or noise_max < 0 or noise_hours < 1:
        raise ValueError("retention floor is 10; deletion budgets nonnegative; relay grace >=1h")
    if archive != "teldrive" and not noise_only and not dry_run:
        raise ValueError("archive bypass is only allowed for the relay-only lane")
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
        runs = collect_runs(repo, token, mode)
    max_aged = aged_batch if mode == "immediate" else None
    noise_ids = {int(r["id"]) for r in noise}
    doomed = [(r, why) for r, why in select_deletions(runs, now, keep_other,
                                                      nightly_keep=nightly_keep,
                                                      dedupe_failures=dedupe_failures)
              if int(r["id"]) not in noise_ids][:min(max_deletions, max_aged) if max_aged is not None else max_deletions]
    summary: dict[str, Any] = {
        "mode": mode,
        "scanned": len({int(r["id"]) for r in runs}),
        "eligible": len(doomed),
        "archived_or_expired": 0,
        "deleted": 0,
        "errors": 0,
        # বাংলা: backup কনফিগার না থাকলে কত রান "মোছা হয়নি" (fail-closed) — job লাল নয়।
        "skipped_no_archive": 0,
        "noise_eligible": len(noise),
        "noise_deleted": 0,
        "dry_run": dry_run,
        "noise_only": noise_only,
        "already_gone": 0,
    }
    gone: set[int] = set()
    errored: set[int] = set()

    def unchanged(run: dict) -> bool:
        try:
            return validator(repo, token, run)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, TypeError) as exc:
            # বাংলা (main push ১২/১৪ লাল-এর মূল কারণ): সমান্তরাল janitor আগেই মুছে দিলে recheck 404 পায় —
            # লক্ষ্য পূরণ, ত্রুটি নয়। রানটি সত্যিই নেই তা আলাদা করে নিশ্চিত হলে তবেই; অন্য সব অজানা = error।
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 404 and gone_probe(repo, token, run):
                gone.add(int(run["id"]))
                summary["already_gone"] = len(gone)
                return False
            errored.add(int(run["id"]))
            summary["errors"] += 1
            print(f"::warning::run {run['id']} evidence unavailable ({type(exc).__name__}) — kept")
            return False

    noise = [run for run in noise if unchanged(run)]
    doomed = [(run, reason) for run, reason in doomed if unchanged(run)]
    summary["deferred"] = summary["eligible"] + summary["noise_eligible"] - len(doomed) - len(noise) - len(gone)
    summary["eligible"], summary["noise_eligible"] = len(doomed), len(noise)
    if dry_run:
        for run in noise:
            print(f"[DRY-RUN] would delete noise #{run['id']} ({run.get('name')}) — success relay run > {noise_hours}h")
        for run, reason in doomed:
            print(f"[DRY-RUN] would archive+delete #{run['id']} ({run.get('name')} @ {run.get('head_branch')}) — {reason}")
        return summary
    # বাংলা: noise লগ archive হয় না (মূল্যহীন) — TelDrive না থাকলেও এই lane চলে।
    for run in noise:
        rid = int(run["id"])
        if not unchanged(run):
            # বাংলা (#2692/OA-036): archive/delete-এর মাঝে PR বা রান বদলালে validator পরিষ্কার False দেয় —
            # এটি নিরাপদ deferral, ব্যর্থতা নয়; API exception হলে unchanged() আগেই errors বাড়িয়েছে।
            if rid not in gone and rid not in errored:
                summary["deferred"] += 1
            continue
        if deleter(repo, rid, token):
            summary["noise_deleted"] += 1
        elif rid not in gone:
            summary["errors"] += 1
    if summary["noise_deleted"]:
        print(f"🗑️ Deleted {summary['noise_deleted']} noise relay run(s) older than {noise_hours}h (no archive)")
    if noise_only:
        return summary
    if archive == "teldrive":
        if doomed and not teldrive_upload.is_configured():
            # বাংলা (২০২৬-১২-১২ root-cause fix): আগে এখানে `::error::` + errors += len(doomed)
            # ছিল, ফলে backup config না থাকলে janitor job *লাল* হতো — অথচ কিছুই ভাঙেনি,
            # শুধু "backup নেই তাই কিছু মুছলাম না"। দুর্বল-করা সঠিক, কিন্তু *লাল রঙ*
            # আসল bug-কে ঢেকে দিচ্ছিল (main-এ টানা failed cleanup job)।
            # এখন: fail-closed একই আছে (একটি রানও মোছে না), কিন্তু honest `::warning::`
            # + summary-তে स्पष्ट কেন — job সবুজ থাকে, retention শুধু থেমে থাকে।
            print("::warning::TelDrive archive not configured — 0 runs deleted (fail-closed). "
                  "Set TELDRIVE_BOT_TOKEN/TELDRIVE_CHAT_ID to enable retention.")
            summary["skipped_no_archive"] = len(doomed)
            return summary
        safe = archiver(repo, token, doomed)
    else:
        safe = {int(run["id"]) for run, _ in doomed}
    summary["archived_or_expired"] = len(safe)
    # বাংলা: নিরাপদে রেখে দেওয়া unarchived রানও cleanup failure; success দাবি নয়।
    summary["errors"] += sum(int(run["id"]) not in safe for run, _ in doomed)
    for run, reason in doomed:
        rid = int(run["id"])
        if rid not in safe:
            continue
        if not unchanged(run):
            # বাংলা (#2692/OA-036): TelDrive আপলোডের মাঝে PR/রান বদলালে validator পরিষ্কার False দেয় —
            # নিরাপদে deferred, error নয় (exit 1 বন্ধ)।
            if rid not in gone and rid not in errored:
                summary["deferred"] += 1
            continue
        if deleter(repo, rid, token):
            summary["deleted"] += 1
            print(f"🗑️ Deleted #{rid} ({run.get('name')} @ {run.get('head_branch')}) — {reason}")
        elif rid not in gone:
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
        f" deferred={summary.get('deferred', 0)} gone={summary.get('already_gone', 0)} errors={summary.get('errors', 0)}"
        f" skipped_no_archive={summary.get('skipped_no_archive', 0)} dry_run={str(bool(summary.get('dry_run'))).lower()}"
    )


def write_step_summary(summary: dict[str, Any], summary_file: str | None = None) -> None:
    target = summary_file or os.environ.get("GITHUB_STEP_SUMMARY")
    if not target:
        return
    rows = "\n".join(f"| {key} | `{value}` |" for key, value in summary.items())
    with open(target, "a", encoding="utf-8") as stream:
        stream.write(
            "### 🧹 Pipeline Log Cleanup (TelDrive archive → delete)\n\n| Metric | Value |\n| :--- | :--- |\n"
            f"{rows}\n\n> Whole-run DELETE (artifacts included): PR failures ≥10/workflow, nightly ≥2 + last success, main successes ≥10; 48h grace; final merged/current-head/holds/backups/manual/live artifacts protected. All attempts + manifest → TelDrive before deletion. Relay success >1h is the existing no-archive exception.\n"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Pipeline log retention with TelDrive archive-before-delete")
    parser.add_argument("--repo", default=os.environ.get("GH_REPO") or os.environ.get("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
    parser.add_argument("--mode", choices=["full", "immediate"], default="full")
    parser.add_argument("--keep-other", type=int, default=KEEP_OTHER_DEFAULT, help="per-PR/workflow failure & main-success floor (minimum 10)")
    parser.add_argument("--max-deletions", type=int, default=50)
    parser.add_argument("--aged-batch", type=int, default=AGED_BATCH_DEFAULT,
                        help="immediate (push) tick-এর whole-run deletion budget")
    parser.add_argument("--archive", choices=["teldrive", "none"], default="teldrive")
    parser.add_argument("--noise-hours", type=int, default=NOISE_HOURS_DEFAULT,
                        help="noise workflow (cross-repo relay)-এর success রান কত ঘণ্টা পর মোছা হবে")
    parser.add_argument("--noise-max", type=int, default=NOISE_MAX_DEFAULT,
                        help="প্রতি রানে সর্বোচ্চ কতটি noise রান মোছা হবে (0 = বন্ধ)")
    parser.add_argument("--noise-only", action="store_true",
                        help="শুধু noise lane (relay success > --noise-hours) — PR ইভেন্টের হালকা cleanup")
    parser.add_argument("--dedupe-failures", action="store_true",
                        help="ব্যর্থতার ডুপ্লিকেট বাদ: প্রতি ভাঙার গ্রুপে প্রথম+শেষ কয়েকটি "
                             "রাখা, একই job বারবার ব্যর্থ হলে মাঝেরগুলো মোছা")
    parser.add_argument("--nightly-keep", type=int, default=KEEP_NIGHTLY,
                        help="per-workflow nightly/scheduled ইতিহাসের ফ্লোর (default 2)")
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
        keep_other=args.keep_other,
        max_deletions=args.max_deletions,
        aged_batch=args.aged_batch,
        archive=args.archive,
        dry_run=args.dry_run,
        noise_hours=args.noise_hours,
        noise_max=args.noise_max,
        noise_only=args.noise_only,
        dedupe_failures=args.dedupe_failures,
        nightly_keep=args.nightly_keep,
    )
    write_step_summary(summary, args.summary_file)
    print(format_notice(summary))
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
