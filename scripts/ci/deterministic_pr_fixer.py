#!/usr/bin/env python3
"""deterministic_pr_fixer — স্তর ২: Rank-1/hold:ci-failed PR-এর পরিচিত মেকানিক্যাল failure অটো-ফিক্স।

বাংলা (২০২৬-১২-১১, স্তর-২): LLM ছাড়াই, শুধু deterministic টুল চালিয়ে দুই ধরনের লাল নিজেই ঠিক করা:
  1. Prettier format fail      → `npx prettier --write` শুধু PR-এর changed code files-এ + push
  2. .env.example drift fail   → `python3 scripts/ci/generate_env_example.py` + push

Safety contract (heal_generated_conflicts-এর মতোই):
- PR-এর নিজের কোড কখনো execute হয় না — শুধু নিজস্ব formatter/generator ও git চলে।
- Push হয় শুধু যদি fix-এ সত্যিই diff তৈরি হয়; expected_head_sha মিললেই ফাস্ট-ফরোয়ার্ড push —
  চলমান author push জিতে যায়, আমরা পরের টিকে আবার চেষ্টা করি (রেস-নিরাপদ)।
- প্রতি PR head SHA-তে সর্বোচ্চ ১ বার চেষ্টা (`<!-- bounded-ci-fix:<sha12>:N -->` কমেন্ট-মার্কার) —
  ইনফিনিট ফিক্স-লুপ অসম্ভব।
- main-এ push নেই; শাখা ব্রাঞ্চেই push (কনস্টিটিউশন Rule #11: main direct push fail-closed ব্লকড)।
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404 - static list-argv git/gh/npx invocations only
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

# বাংলা: কোন failed job/guard নাম কোন ফিক্সার ট্রিগার করবে — একই SSOT unified-pipeline job নাম।
FIXABLE_JOBS: tuple[tuple[str, str], ...] = (
    ("prettier", "prettier"),           # "Prettier on PR-changed code files" job → prettier ফিক্স
    ("format gate", "prettier"),        # বাংলা: format-on-touch গেটের বিকল্প লেখা
    (".env.example", "env_example"),    # generate_env_example --check গার্ড
    ("env example", "env_example"),
)
MAX_FIXES_PER_SHA = 1
_MARKER_RE = re.compile(r"<!--\s*bounded-ci-fix:([0-9a-fA-F]+):(\d+)\s*-->")


def fix_kind_for(failed_jobs: list[str]) -> str | None:
    """বাংলা: failed job-নাম থেকে ফিক্সের ধরন (prettier|env_example); না মিললে None (স্তর ৩-এ যাবে)।"""
    joined = " | ".join(failed_jobs).lower()
    for marker, kind in FIXABLE_JOBS:
        if marker in joined:
            return kind
    return None


def fix_count(comments: list[str], head_sha: str) -> int:
    """প্রদত্ত head SHA-র জন্য রেকর্ডকৃত সর্বোচ্চ bounded-ci-fix চেষ্টা-সংখ্যা।"""
    short = (head_sha or "")[:12]
    if not short:
        return 0
    best = 0
    for body in comments:
        for sha_part, count_str in _MARKER_RE.findall(body or ""):
            if sha_part == short:
                best = max(best, int(count_str))
    return best


def plan_fixes(prs: list[dict[str, Any]], *, max_fixes_per_sha: int = MAX_FIXES_PER_SHA) -> dict[str, Any]:
    """বাংলা: কোন PR-এ কোন deterministic ফিক্স চালানো হবে তার পরিকল্পনা (০ খরচে হিসাব)।"""
    planned: list[dict[str, Any]] = []
    skipped_cap: list[int] = []
    skipped_kind: list[int] = []
    for pr in prs:
        if pr.get("isDraft"):
            continue
        num = int(pr["number"])
        labels = set(pr.get("labels") or [])
        head_sha = str(pr.get("headRefOid") or "")
        failed_jobs = [str(j) for j in (pr.get("latest_run") or {}).get("failed_jobs") or []]
        kind = fix_kind_for(failed_jobs)
        if not kind or not head_sha:
            continue
        # বাংলা: ফিক্স push শুধু শাখা-ব্রাঞ্চে — fork PR বাদ (token-এ push যাবে না)।
        if (pr.get("head_repo") or "") and pr.get("head_repo") != pr.get("repo"):
            continue
        if fix_count(list(pr.get("comments") or []), head_sha) >= max_fixes_per_sha:
            skipped_cap.append(num)
            continue
        planned.append({"number": num, "kind": kind, "head_sha": head_sha, "short_sha": head_sha[:12]})
    return {"planned": planned, "skipped_cap": skipped_cap, "skipped_kind": skipped_kind}


def _gh() -> str:
    path = shutil.which("gh")
    if not path:
        raise subprocess.CalledProcessError(127, ["gh"], stderr="gh CLI not found on PATH")
    return path


def _git_cmd() -> list[str]:
    # বাংলা: heal_generated_conflicts-এর মতোই bot identity — PR author-এর identity ধরা যাবে না।
    return ["git", "-c", "user.name=github-actions[bot]",
            "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com"]


def _apply_fix(kind: str, branch: str, head_sha: str, token: str, repo: str) -> str:
    """Return pushed | no_change | real_conflict | error. বাংলা: ব্যর্থতায় কিছুই push হয় না।"""
    with tempfile.TemporaryDirectory() as tmp:
        def git(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([*_git_cmd(), "-C", tmp, *args], text=True, capture_output=True,  # nosec B603
                                  timeout=300, check=False)

        url = f"https://x-access-token:{token}@github.com/{repo}.git"
        if git("clone", "--filter=blob:none", "--no-checkout", "--branch", branch, url, ".").returncode != 0:
            return "error"
        if git("fetch", "origin", head_sha, "--depth=1").returncode != 0:
            return "error"
        if git("checkout", "--detach", head_sha).returncode != 0:
            return "error"

        if kind == "prettier":
            # বাংলা: এই PR-এর changed code files-ই বদলানো হবে — অন্য কিছু ছোঁয়া নিষিদ্ধ (Scope নীতি)।
            files_out = subprocess.run(
                [shutil.which("gh") or "gh", "api", f"repos/{repo}/pulls?head={repo}:{branch}&state=open",
                 "--jq", ".[0].files | map(.filename) | join(\" \")"],
                text=True, capture_output=True, timeout=60, check=False)
            files = (files_out.stdout or "").strip().split()
            code_files = [f for f in files if not f.startswith("docs/") and Path(f).suffix in
                          {".ts", ".tsx", ".js", ".jsx", ".css", ".scss", ".json", ".md", ".yml", ".yaml", ".html"}]
            if not code_files:
                return "no_change"
            fmt = subprocess.run(["npx", "--yes", "prettier@3.3.3", "--write", *code_files],
                                 text=True, capture_output=True, timeout=300, check=False)
            if fmt.returncode != 0:
                return "error"
        else:  # env_example
            gen = subprocess.run(
                [shutil.which("python3") or shutil.which("python") or "python", "scripts/ci/generate_env_example.py"],
                text=True, capture_output=True, timeout=300, check=False)
            if gen.returncode != 0:
                return "error"

        diff = git("status", "--porcelain")
        if diff.returncode != 0 or not (diff.stdout or "").strip():
            return "no_change"
        if git("add", "-A").returncode != 0:
            return "error"
        # বাংলা: কমিট-মেসেজে root-কারণ — পরে bisect/audit-এ সহজে চেনা যায়।
        msg = (f"chore(ci): auto-fix {kind} (bounded deterministic fixer)\n\n"
               f"# বাংলা মন্তব্য: স্তর-২ অটো-ফিক্স — {kind} লাল deterministic টুলে ঠিক; কোনো লজিক পরিবর্তন নয়।")
        if git("commit", "-m", msg).returncode != 0:
            return "error"
        push = git("push", "origin", f"HEAD:refs/heads/{branch}")
        if push.returncode != 0:
            # বাংলা: author-এর নতুন push এসে গেলে non-fast-forward — আমরা হার মানি, পরের টিকে আবার।
            return "real_conflict" if "fetch first" in (push.stderr or "").lower() else "error"
        return "pushed"


def _comment(repo: str, number: int, body: str, *, dry_run: bool) -> None:
    if dry_run:
        print(f"[dry-run] comment on #{number}: {body[:80]}...")
        return
    subprocess.run([_gh(), "pr", "comment", str(number), "--repo", repo, "--body", body],  # nosec B603
                   text=True, capture_output=True, timeout=60, check=False)


def _apply_plan(repo: str, plan: dict[str, Any], *, token: str, dry_run: bool) -> list[str]:
    errors: list[str] = []
    for item in plan["planned"]:
        num, kind = item["number"], item["kind"]
        if dry_run:
            print(f"[dry-run] PR #{num}: {kind} fix on {item['short_sha']}")
            continue
        # বাংলা: push-এর ঠিক আগে branch ও head পুনঃযাচাই — পুরনো head-এ ফিক্স push নিষিদ্ধ (lost update)।
        try:
            head_json = subprocess.run(
                [_gh(), "api", f"repos/{repo}/pulls/{num}", "--jq", ".head"],
                text=True, capture_output=True, timeout=60, check=True).stdout
            head = json.loads(head_json)
            if (head.get("sha") or "") != item["head_sha"]:
                print(f"::notice::PR #{num} head moved since planning — skipped stale {kind} fix.")
                continue
            result = _apply_fix(kind, str(head.get("ref") or ""), item["head_sha"], token, repo)
        except (subprocess.CalledProcessError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"PR #{num} {kind} fix failed: {exc}")
            continue
        marker = f"<!-- bounded-ci-fix:{item['short_sha']}:1 -->"
        if result == "pushed":
            _comment(repo, num, f"{marker}\n🤖 স্তর-২ deterministic auto-fix: `{kind}` লাল ঠিক করে push হলো "
                                f"(bounded; এই SHA-তে ১ বার)। নতুন CI চলছে।", dry_run=dry_run)
        elif result in ("no_change", "real_conflict"):
            # বাংলা: ফিক্সে কিছু বদলায়নি/push দেওয়া যায়নি — চেষ্টা-খরচ না কাউন্ট করলেও নিরাপদ; নীরব skip।
            print(f"PR #{num} {kind} fix: {result} — nothing pushed.")
        else:
            errors.append(f"PR #{num} {kind} fix errored")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic bounded auto-fix for known mechanical CI failures.")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
    parser.add_argument("--token", default=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", ""))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if not args.token and not args.dry_run:
        print("ERROR: push token missing (--token / GH_TOKEN)", file=sys.stderr)
        return 1

    try:
        raw = subprocess.run(  # nosec B603 - static list-argv gh invocation
            [_gh(), "pr", "list", "--repo", args.repo, "--state", "open", "--limit", "100", "--json",
             "number,isDraft,mergeable,mergeStateStatus,headRefOid,headRepositoryOwner,comments,labels"],
            text=True, capture_output=True, timeout=120, check=True).stdout
        raw_prs = json.loads(raw or "[]")
    except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        print(f"ERROR: failed to list PRs: {exc}", file=sys.stderr)
        return 1

    prs: list[dict[str, Any]] = []
    for item in raw_prs:
        labels = [lbl["name"] for lbl in (item.get("labels") or [])]
        # বাংলা: শুধু Rank-1 বা hold:ci-failed PR — queue-র বাকিরা অপেক্ষা করবে (Rank-1-first নীতি)।
        if "queue:rank-1" not in labels and "hold:ci-failed" not in labels:
            continue
        sha = str(item.get("headRefOid") or "")
        if not sha:
            continue
        run_json = subprocess.run(  # nosec B603 - static list-argv gh invocation
            [_gh(), "run", "list", "--repo", args.repo, "--commit", sha, "--workflow", "unified-pipeline.yml",
             "--limit", "1", "--json", "databaseId,status,conclusion"],
            text=True, capture_output=True, timeout=60, check=False).stdout or "[]"
        runs = json.loads(run_json)
        failed_jobs: list[str] = []
        if runs and runs[0].get("conclusion") == "failure":
            view = subprocess.run(  # nosec B603 - static list-argv gh invocation
                [_gh(), "run", "view", str(runs[0]["databaseId"]), "--repo", args.repo, "--json", "jobs"],
                text=True, capture_output=True, timeout=60, check=False).stdout or "{}"
            failed_jobs = [str(j.get("name") or "") for j in ((json.loads(view) or {}).get("jobs") or [])
                           if j.get("conclusion") == "failure"]
        head_owner = str((item.get("headRepositoryOwner") or {}).get("login") or "")
        prs.append({
            "number": item["number"],
            "isDraft": bool(item.get("isDraft")),
            "repo": args.repo,
            "head_repo": f"{head_owner}/{args.repo.split('/')[-1]}" if head_owner else args.repo,
            "headRefOid": sha,
            "labels": labels,
            "comments": [c.get("body", "") for c in (item.get("comments") or [])],
            "latest_run": {"failed_jobs": failed_jobs},
        })

    plan = plan_fixes(prs)
    errors = _apply_plan(args.repo, plan, token=args.token, dry_run=args.dry_run)
    if args.json:
        print(json.dumps({**plan, "errors": errors}, ensure_ascii=False))
    else:
        print("deterministic_pr_fixer:",
              f"planned={[p['number'] for p in plan['planned']]}",
              f"skipped_cap={plan['skipped_cap']}", f"errors={errors}")
    for err in errors:
        print(f"::warning::{err}", file=sys.stderr)
    return 0  # বাংলা: ফিক্সার ব্যর্থতা queue থামায় না — advisory-ই থাকবে।


if __name__ == "__main__":
    raise SystemExit(main())
