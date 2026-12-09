#!/usr/bin/env python3
"""Owner-approval lane: out-of-queue hold, single bundle PR, release on owner Approve (#1420).

বাংলা মন্তব্য — পুরো প্রবাহ:
  0. `precheck` (PR আসামাত্র, full CI-র আগে): একই admin SSOT; লাগলে early hold।
  1. trusted-base guard OWNER_REVIEW দিলে `hold`: PR-এ `hold:owner-review`
     লেবেল (queue:needs-fix-এর মতো queue-এর বাইরে, rank নেই — বাকি queue চলে),
     কেন admin লাগবে তার তালিকা একটি মন্তব্যে, তারপর `bundle`।
  2. `bundle`: একাধিক অপেক্ষমাণ admin PR থাকলে সবচেয়ে পুরনোটায় বাকিগুলো fold
     (pr_queue_consolidation.fold_branch) → একটিই PR, একবার Approve।
  3. org owner PR-এর "Approve" বাটন চাপলে pr-queue-controller.yml → `approved`:
     approver allowlist-এ আছে কি না দেখে লেবেল সরায় ও landing আবার চালায় (main সরে গেলে
     নিজে update নয় — Rank-1 waker; শুধু Rank-1 PR-ই update হয়)।
     merge-এর চূড়ান্ত কর্তৃপক্ষ তবুও trusted-base guard (owner_approval যাচাই)।
এই স্ক্রিপ্ট কখনো merge করে না।
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))

import tiny_brain_pr_guard as guard

NEEDS_OWNER_REVIEW = "hold:owner-review"
CONSOLIDATED = "queue:consolidated"
HOLD_MARKER = "<!-- owner-approval-hold -->"
CONFLICT_MARKER = "<!-- owner-bundle-conflict -->"
PROVENANCE_MARKER = "<!-- owner-approval-provenance -->"
# বাংলা: এগুলো থাকলে bundle-এ নেওয়া হয় না (নিজস্ব সমস্যা আগে মিটুক)।
SKIP_LABELS = {"queue:needs-fix", "hold:ci-failed", "hold:needs-fix", "queue:blocked", "hold:fold-conflict", "queue:no-consolidate"}
LANDING_JOB = "PR Landing Decision"
MAX_FOLDS = 5

Gh = Callable[..., Any]


class GitHubAPIError(RuntimeError):
    """বাংলা: log/annotation-এ শুধু fixed operation ও HTTP status; token/response/URL নয়।"""

    def __init__(self, args: tuple[str, ...], stderr: str):
        method, endpoint = (args[1], args[2]) if len(args) >= 3 and args[0] == "-X" else ("GET", args[0])
        method = method if method in {"GET", "POST", "PATCH", "PUT", "DELETE"} else "unknown"
        parts = endpoint.split("?", 1)[0].split("/")
        resource = next((name for name in ("labels", "comments", "reviews", "files") if name in parts), "api")
        status = re.search(r"\(HTTP ([1-5][0-9]{2})\)", stderr)
        super().__init__(f"GitHub API operation={method}:{resource} status={status[1] if status else 'unknown'}")


def gh(*args: str, payload: dict | None = None, check: bool = True) -> Any:
    cmd = ["gh", "api", *args]
    if payload is not None:
        cmd += ["--input", "-"]
    result = subprocess.run(cmd, input=json.dumps(payload) if payload is not None else None,  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
                            text=True, capture_output=True, timeout=60, check=False)
    if result.returncode != 0:
        if check:
            raise GitHubAPIError(args, result.stderr)
        return None
    # বাংলা: 201/204 খালি body = সফল ({}); ব্যর্থতা = None।
    return json.loads(result.stdout) if result.stdout.strip() else {}


def _labels(pr: dict) -> set[str]:
    return {str(item.get("name")) for item in pr.get("labels") or [] if isinstance(item, dict)}


def _upsert_comment(repo: str, number: int, marker: str, body: str, api: Gh) -> None:
    comments = api(f"repos/{repo}/issues/{number}/comments?per_page=100") or []
    mine = [c for c in comments if marker in str(c.get("body") or "")]
    if mine:
        api("-X", "PATCH", f"repos/{repo}/issues/comments/{mine[-1]['id']}", payload={"body": body})
    else:
        api("-X", "POST", f"repos/{repo}/issues/{number}/comments", payload={"body": body})


def hold_comment(reasons: list[str], approvers: set[str], *, early: bool = False) -> str:
    lines = "\n".join(f"- `{reason}`" for reason in reasons) or "- (advisor hold — বিস্তারিত run summary-তে)"
    names = ", ".join(f"@{name}" for name in sorted(approvers)) or "(config/owner_approvers.json খালি)"
    # বাংলা: early = PR আসামাত্র (full CI-র আগে) hold; Approve-এর পর queue-তে ফিরে Rank-1 হলে একবার full CI।
    status = ("Full CI এখনো চালানো হয়নি — Approve-এর পর Rank-1 হলে একবারই চলবে, সবুজ হলে merge।"
              if early else "CI সবুজ।")
    return (f"{HOLD_MARKER}\n### 🔐 Admin approval দরকার — PR queue-এর বাইরে রাখা হলো\n\n"
            f"{status} এই পরিবর্তনগুলো admin-critical (#1420 নীতি):\n{lines}\n\n"
            f"**করণীয়:** নিচের যেকোনো org owner PR-এর **Files changed → Review changes → Approve** চাপুন: {names}\n"
            "Approve-এর পর PR নিজে থেকেই queue-তে ফিরে merge হবে। অনুমোদিত admin-sensitive পরিবর্তন একই থাকলে আবার Approve লাগবে না; নতুন sensitive পরিবর্তনে লাগবে।\n"
            "এর মধ্যে বাকি queue থেমে থাকে না।")


def _delete_label(api: Gh, repo: str, number: int, label: str) -> None:
    """Delete a PR label idempotently: ignore 404 (already absent), re-raise real errors."""
    try:
        api("-X", "DELETE", f"repos/{repo}/issues/{number}/labels/{quote(label, safe='')}")
    except GitHubAPIError as exc:
        if "status=404" not in str(exc):
            raise


def hold(repo: str, number: int, reasons: list[str], *, api: Gh = gh, folder: Callable[..., str] | None = None,
         early: bool = False, do_bundle: bool = True) -> dict:
    pr = api(f"repos/{repo}/pulls/{number}")
    if pr.get("state") != "open":
        return {"held": False, "reason": "pr_not_open"}
    # বাংলা (#996): owner-hold আগে লিখি; publication failure কখনো অদৃশ্য held-success নয়।
    # API writes required; rank cleanup ব্যর্থ হলেও hold-label থাকায় queue fail-closed থাকে।
    if NEEDS_OWNER_REVIEW not in _labels(pr):
        api("-X", "POST", f"repos/{repo}/issues/{number}/labels", payload={"labels": [NEEDS_OWNER_REVIEW]})
    for label in _labels(pr):
        if label.startswith("queue:rank-"):
            _delete_label(api, repo, number, label)
    allowed, _ = guard.load_owner_approvers()
    _upsert_comment(repo, number, HOLD_MARKER, hold_comment(reasons, allowed, early=early), api)
    return {"held": True, "bundle": bundle(repo, api=api, folder=folder) if do_bundle else None}


def precheck(repo: str, number: int, *, api: Gh = gh) -> dict:
    """বাংলা: PR আসামাত্র (full CI-র আগে) admin লাগবে কি না — শুধু GitHub API-র diff, PR code চলে না।

    সিদ্ধান্ত landing guard-এর একই SSOT (`guard.admin_reasons` + unverified bridge) থেকে। admin লাগলে
    এবং এই পরিবর্তনে allowlisted owner-এর Approve না থাকলে → early hold (queue-এর বাইরে)। আর admin না
    লাগলে (যেমন author admin-path বাদ দিয়েছে) পুরনো hold লেবেল সরে — PR queue-তে ফেরে।
    bundle এখানে নয় (PR context-এ push-যোগ্য PAT নেই) — main-push auto-update বা landing-hold করে।
    চূড়ান্ত কর্তৃপক্ষ landing-এর trusted guard; precheck evidence/write failure-ও fail-closed।
    """
    pr = api(f"repos/{repo}/pulls/{number}")
    if pr.get("state") != "open":
        return {"admin": False, "held": False, "reason": "pr_not_open"}
    head_sha, base_sha = pr["head"]["sha"], pr["base"]["sha"]
    files = guard._changed_files(f"repos/{repo}/pulls/{number}", pr.get("changed_files"), api)
    reasons = guard.admin_reasons(files, repo=repo, head_sha=head_sha, api=api)
    if guard.is_unverified_bridge_pr(pr):
        reasons.append("bridge_submitter_unverified")
    if not reasons:
        if NEEDS_OWNER_REVIEW in _labels(pr):
            _delete_label(api, repo, number, NEEDS_OWNER_REVIEW)
        return {"admin": False, "held": False}
    approver = guard.owner_approval(pr, files, repo=repo, head_sha=head_sha, base_sha=base_sha, api=api)
    if approver:
        current = api(f"repos/{repo}/pulls/{number}")
        if ((current.get("head") or {}).get("sha") != head_sha
                or (current.get("base") or {}).get("sha") != base_sha or current.get("state") != "open"):
            raise RuntimeError("approval_candidate_changed")
        # বাংলা: একই-PR পুরোনো verified approval হলেও stale owner label সরাতে হবে।
        if NEEDS_OWNER_REVIEW in _labels(pr):
            _delete_label(api, repo, number, NEEDS_OWNER_REVIEW)
        if " via " in approver:
            # বাংলা: public বা bundle-source verified approval-এর provenance স্পষ্ট রাখি।
            _upsert_comment(repo, number, PROVENANCE_MARKER, (
                f"{PROVENANCE_MARKER}\n✅ approved by {approver}\n\n"
                "বর্তমান admin-sensitive পরিবর্তন আগের owner-অনুমোদিত source-এর সাথে মিলেছে "
                "(প্রযোজ্য diff/blob provenance যাচাই হয়েছে) — আবার Approve নয়; নতুন commit-এ পুনর্যাচাই হবে।"), api)
        return {"admin": True, "held": False, "approved_by": approver}
    result = hold(repo, number, reasons, api=api, early=True, do_bundle=False)
    return {"admin": True, "held": bool(result.get("held")), "reasons": reasons}


def bundle_candidates(repo: str, api: Gh) -> list[dict]:
    issues = api(f"repos/{repo}/issues?state=open&labels={NEEDS_OWNER_REVIEW}&per_page=100", check=False) or []
    candidates = []
    for issue in issues:
        if "pull_request" not in issue:
            continue
        pr = api(f"repos/{repo}/pulls/{issue['number']}", check=False)
        if not pr or pr.get("state") != "open" or pr.get("draft"):
            continue
        if str(((pr.get("head") or {}).get("repo") or {}).get("full_name") or "").lower() != repo.lower():
            continue
        if _labels(pr) & SKIP_LABELS:
            continue
        candidates.append(pr)
    return sorted(candidates, key=lambda item: int(item["number"]))


def bundle(repo: str, *, api: Gh = gh, folder: Callable[..., str] | None = None,
           checker: Callable[..., dict] | None = None, waker: Callable[[str], bool] | None = None) -> dict:
    """বাংলা: সবচেয়ে পুরনো admin PR = host; বাকিগুলো তাতে fold করে বন্ধ। conflict হলে আলাদা থাকে।"""
    report: dict[str, list[int]] = {"folded": [], "conflict": [], "error": []}
    candidates = bundle_candidates(repo, api)
    # বাংলা: policy rollout বা routine push-এর পরে আগের verified approval-ও hold মুক্ত করে।
    # বিদ্যমান main-push bundle trigger-এই bounded recovery; নতুন workflow নয়।
    waiting = []
    for pr in candidates[:MAX_FOLDS + 1]:
        number = int(pr["number"])
        try:
            verdict = (checker or precheck)(repo, number, api=api)
        except (RuntimeError, ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
            report["error"].append(number)
            continue  # বাংলা: unknown approval-এ fold/release কোনোটিই নয়।
        if verdict.get("held") is True:
            waiting.append(pr)
        elif verdict.get("held") is False:
            report.setdefault("released", []).append(number)
        else:
            report["error"].append(number)
    if report.get("released"):
        (waker or _wake_rank1)(repo)  # বাংলা: শুধু আসল Rank-1 update/rerun পাবে।
    candidates = waiting
    if len(candidates) < 2:
        return report
    if folder is None:
        from pr_queue_consolidation import fold_branch as folder  # type: ignore[no-redef]
    host, followers = candidates[0], candidates[1:MAX_FOLDS + 1]
    host_ref = host["head"]["ref"]
    short_repo = repo.split("/", 1)[-1]
    for pr in followers:
        number = int(pr["number"])
        result = folder(short_repo, host_ref, number, os.environ.get("GH_TOKEN", ""))
        if result in {"merged", "noop"}:
            labels = sorted((_labels(pr) - {NEEDS_OWNER_REVIEW}) | {CONSOLIDATED})
            labels = [label for label in labels if not label.startswith("queue:rank-")]
            api("-X", "PUT", f"repos/{repo}/issues/{number}/labels", payload={"labels": labels}, check=False)
            api("-X", "POST", f"repos/{repo}/issues/{number}/comments", check=False, payload={
                "body": f"🔀 Admin-approval bundle: এই PR #{host['number']}-এ fold হলো — সেখানে একবার Approve-ই যথেষ্ট।"})
            api("-X", "PATCH", f"repos/{repo}/pulls/{number}", payload={"state": "closed"}, check=False)
            report["folded"].append(number)
        elif result == "conflict":
            _upsert_comment(repo, number, CONFLICT_MARKER, (
                f"{CONFLICT_MARKER}\n⚠️ Admin bundle #{host['number']}-এ fold করতে গিয়ে merge conflict — "
                "এই PR আলাদাভাবেই Approve লাগবে (বা conflict মিটিয়ে push করুন)।"), api)
            report["conflict"].append(number)
        else:
            report["error"].append(number)
    if report["folded"]:
        folded = ", ".join(f"#{n}" for n in report["folded"])
        api("-X", "POST", f"repos/{repo}/issues/{host['number']}/comments", check=False, payload={
            "body": f"🔀 Admin-approval bundle: {folded} এই PR-এ fold হয়েছে। CI আবার চলবে; আগের sensitive approval মিললে আবার Approve নয়।"})
    print(f"::notice::owner bundle host=#{host['number']} {json.dumps(report)}")
    return report


def _rerun_landing(repo: str, head_sha: str, api: Gh) -> bool:
    runs = api(f"repos/{repo}/actions/workflows/unified-pipeline.yml/runs?head_sha={head_sha}&event=pull_request&per_page=5",
               check=False) or {}
    for run in runs.get("workflow_runs") or []:
        jobs = api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100", check=False) or {}
        for job in jobs.get("jobs") or []:
            if job.get("name") == LANDING_JOB and job.get("status") == "completed":
                if job.get("conclusion") == "skipped":
                    # বাংলা: early hold-এর হালকা (WAITING) run — landing একা rerun করলে আবার skip হয়;
                    # পুরো run rerun → live queue-check: Rank-1 হলে full CI, নইলে WAITING (পরে auto-wake)।
                    return api("-X", "POST", f"repos/{repo}/actions/runs/{run['id']}/rerun", check=False) is not None
                return api("-X", "POST", f"repos/{repo}/actions/jobs/{job['id']}/rerun", check=False) is not None
    return False


def _wake_rank1(repo: str) -> bool:
    """বাংলা: trusted main-এর Rank-1 waker — approved PR যদি এখন Rank-1 হয় তবেই update/rerun হয়;
    নইলে কিছু নয় (নিজের পালায় queue-advance / main-push auto-update জাগাবে)।"""
    script = Path(__file__).with_name("sync_pr_queue_labels.py")
    try:
        done = subprocess.run([sys.executable, str(script), "--live-queue", "--wake-waiting", "--repo", repo],  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
                              timeout=180, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def approved(repo: str, number: int, reviewer: str, *, api: Gh = gh,
             waker: Callable[[str], bool] = _wake_rank1) -> dict:
    allowed, never = guard.load_owner_approvers()
    pr = api(f"repos/{repo}/pulls/{number}")
    login = reviewer.lower()
    author = str((pr.get("user") or {}).get("login") or "").lower()
    if login not in allowed or login in never or login == author:
        print(f"::notice::{reviewer} is not an allowlisted org owner for this PR; approval ignored.")
        return {"released": False, "reason": "not_an_owner_approver"}
    if pr.get("state") != "open" or NEEDS_OWNER_REVIEW not in _labels(pr):
        return {"released": False, "reason": "no_owner_hold"}
    _delete_label(api, repo, number, NEEDS_OWNER_REVIEW)
    main_sha = (api(f"repos/{repo}/git/ref/heads/main").get("object") or {}).get("sha")
    head_sha = pr["head"]["sha"]
    if pr["base"]["sha"] != main_sha or pr.get("mergeable_state") == "behind":
        # বাংলা (মালিকের নিয়ম, ২০২৬-১২-০৩): শুধু Rank-1 PR update হয়। তাই এখানে সরাসরি update-branch নয় —
        # Rank-1 waker চালাই: এই PR এখন Rank-1 হলে সেটাই update করে (full CI), নইলে PR নিজের পালার অপেক্ষায়।
        action = "wake_rank1" if waker(repo) else "await_queue"
    else:
        action = "rerun_landing" if _rerun_landing(repo, head_sha, api) else "await_next_ci"
    api("-X", "POST", f"repos/{repo}/issues/{number}/comments", check=False, payload={
        "body": f"✅ @{reviewer} (org owner) Approve করেছেন — admin hold উঠল, PR queue-তে ফিরল (`{action}`)।"})
    return {"released": True, "action": action}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["hold", "bundle", "approved", "precheck"])
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", guard.REPO))
    parser.add_argument("--pr", type=int)
    parser.add_argument("--reviewer", default=os.getenv("REVIEWER", ""))
    args = parser.parse_args(argv)
    if args.command == "bundle":
        print(json.dumps(bundle(args.repo)))
        return 0
    if not args.pr:
        parser.error("--pr is required")
    if args.command == "precheck":
        # বাংলা (#996): evidence/publication ব্যর্থ হলে held=true/exit1 — approval bypass নয়।
        code = 0
        try:
            result = precheck(args.repo, args.pr)
        except Exception as exc:
            detail = f"; {exc}" if isinstance(exc, GitHubAPIError) else ""
            print(f"::error::Admin precheck unavailable ({type(exc).__name__}){detail}; approval state not verified.")
            result = {"admin": None, "held": True, "reason": "precheck_unavailable"}
            code = 1
        out = os.getenv("GITHUB_OUTPUT")
        if out:
            with open(out, "a", encoding="utf-8") as stream:
                stream.write(f"held={'true' if result.get('held') else 'false'}\n")
        print(json.dumps(result))
        return code
    if args.command == "hold":
        try:
            reasons = json.loads(os.getenv("ADMIN_REASONS") or "[]")
        except ValueError:
            reasons = []
        if not reasons and os.getenv("HOLD_REASON") and os.getenv("HOLD_REASON") != "owner_approval_required":
            reasons = [os.environ["HOLD_REASON"]]
        print(json.dumps(hold(args.repo, args.pr, [str(r) for r in reasons])))
        return 0
    print(json.dumps(approved(args.repo, args.pr, args.reviewer)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
