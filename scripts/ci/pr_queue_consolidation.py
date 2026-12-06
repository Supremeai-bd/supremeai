#!/usr/bin/env python3
"""PR queue auto-consolidation — Rank 3+ PRs fold into the Rank-2 branch (single Owner Review).

বাংলা মন্তব্য:
  • Rank 1 সম্পূর্ণ স্বাধীন — কখনো base বা follower নয়।
  • প্রথম যোগ্য PR (Rank 2) = consolidation base; পরের যোগ্য PR-গুলো base ব্রাঞ্চে merge হয়ে
    সফল হলে follower PR বন্ধ হয় (মন্তব্যসহ) — Owner একটিই PR রিভিউ করেন।
  • কনফ্লিক্ট হলে merge abort → follower-এ `queue:needs-fix` + `queue:fold-conflict`, rank-label সরে
    (sync_pr_queue_labels.build_label_plan এই মার্কার মানে)। প্রতি রানে আবার চেষ্টা — সমাধান হলে fold।
  • Rolling base: base-এর মোট diff + follower diff > ~90,000 অক্ষর হলে সেই follower নতুন base।
  • বাদ: fork PR, Dependabot, draft, mirror/* auto-sync PR, `queue:no-consolidate` opt-out, অন্য hold।
  • CI নীতি (মালিকের সিদ্ধান্ত, #1369 — ক্রমিক queue):
      – Base নির্বাচনে CI দেখা হয় না: Rank 2 লাল হলেও base থাকে; নিচের সবুজ PR base-এ লাফ দেয় না
        (ক্রমে সে এমনিতেও Rank 2-এর পরে merge হতো — লাফালে শুধু ক্রম ভাঙে, লাভ নেই)।
      – Follower শুধু সবুজ হলে fold (লাল base-এও) — প্রমাণিত-ভাঙা কোড base-কে লাল করবে না (#1293)।
      – "stale red": fail হওয়া সব check বর্তমান main commit-এর আগে শুরু → fold-যোগ্য নয়, কিন্তু এখানে
        branch update-ও নয় (মালিকের নিয়ম, ২০২৬-১২-০৩: শুধু Rank-1 update হয়) — নিজের পালা এলে
        Rank-1 updater (main-push auto-update / queue-advance) তাকে update করে।
      – "fresh red" (বর্তমান main-এর পরেও fail) → fold নয়।
  কোনো নতুন workflow নয় — auto-update-open-prs জবের `sync_pr_queue_labels.py --consolidate` থেকে চলে।
"""

from __future__ import annotations

import json
import os
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import tempfile
from datetime import datetime
from typing import Any, Callable

ORG = "Supremeai-bd"
DIFF_BUDGET = 90_000
MAX_FOLDS_PER_RUN = 5
FOLD_CONFLICT_LABEL = "queue:fold-conflict"
NEEDS_FIX_LABEL = "queue:needs-fix"
CONSOLIDATED_LABEL = "queue:consolidated"
OPT_OUT_LABEL = "queue:no-consolidate"
# বাংলা (#1420): admin PR routine PR-এ fold হয় না — owner_approval.py-এর নিজস্ব bundle আছে।
OTHER_HOLDS = {"hold:needs-fix", "queue:blocked", "queue:needs-owner-review"}
BOT_AUTHORS = {"dependabot", "dependabot[bot]", "app/dependabot"}
# বাংলা: CI-স্বাস্থ্য — লাল PR কখনো fold নয় (#1293 লাল অবস্থায় #1289-এ fold হয়ে base-কে লাল করেছিল)।
CI_FAIL_CONCLUSIONS = {"FAILURE", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}
# বাংলা: merge-এর পর যে generated ফাইল textual merge-এ stale থাকে, সেগুলো পুনর্জেনারেট (generator, output)।
REGENERATORS = (("scripts/ops/generate_script_index.py", "scripts/ops/_INDEX.md"),)


def _parse_ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def ci_state(checks: list[dict[str, Any]] | None, main_since: datetime | None = None) -> str:
    """Pure: statusCheckRollup → "failed" | "stale" | "pending" | "ok" (SKIPPED/CANCELLED/NEUTRAL ≠ ব্যর্থ)।

    বাংলা: main_since (বর্তমান main commit-এর সময়) দিলে — fail হওয়া সব check তার আগে শুরু হলে "stale"।
    কোনো check-এর সময় অজানা হলে fail-safe "failed"।
    """
    rows = [c for c in checks or [] if isinstance(c, dict)]
    failing = [c for c in rows if str(c.get("conclusion") or c.get("state") or "").upper() in CI_FAIL_CONCLUSIONS]
    if failing:
        starts = [_parse_ts(c.get("startedAt")) for c in failing]
        if main_since is not None and all(t is not None and t < main_since for t in starts):
            return "stale"
        return "failed"
    if any(str(c.get("status") or "COMPLETED").upper() != "COMPLETED" for c in rows):
        return "pending"
    return "ok"


def is_excluded(meta: dict[str, Any]) -> bool:
    """Fork / Dependabot / draft / mirror bot / opt-out / hold PR কখনো consolidate হয় না।

    বাংলা: CI এখানে দেখা হয় না — base-এ CI অপ্রাসঙ্গিক, follower-এর CI plan_consolidation দেখে।
    """
    labels = set(meta.get("labels") or ())
    head = str(meta.get("head") or "")
    return bool(
        meta.get("fork")
        or str(meta.get("author") or "").lower() in BOT_AUTHORS
        or head.startswith(("dependabot/", "mirror/"))
        or meta.get("draft")
        or OPT_OUT_LABEL in labels
        or labels & OTHER_HOLDS
        or (NEEDS_FIX_LABEL in labels and FOLD_CONFLICT_LABEL not in labels)
    )


def plan_consolidation(
    entries: list[dict[str, Any]],
    repo: str,
    meta: dict[int, dict[str, Any]],
    budget: int = DIFF_BUDGET,
) -> list[tuple[int, int]]:
    """Pure core: ক্রমানুসারে (base_pr, follower_pr) fold-জোড়া — rolling base সহ।"""
    folds: list[tuple[int, int]] = []
    base: int | None = None
    total = 0
    for idx, entry in enumerate(entries):
        if idx == 0 or entry["repo"] != repo or entry.get("status", "open") != "open":
            continue  # Rank 1 স্বাধীন; needs-fix/blocked স্ট্যাটাস বাদ
        pr = int(entry["pr"])
        info = meta.get(pr)
        if info is None or is_excluded(info):
            continue
        size = info.get("size")
        size = budget + 1 if size is None else int(size)  # diff অজানা/অতিবড় → নিজেই base
        conflicted = FOLD_CONFLICT_LABEL in set(info.get("labels") or ())
        if base is None or total + size > budget:
            if conflicted:
                continue  # কনফ্লিক্টেড PR base হবে না
            base, total = pr, size  # বাংলা: base-এর CI যা-ই হোক (লাল/pending) — ক্রম অটুট (#1369)
            continue
        if info.get("ci", "ok") != "ok":
            continue  # follower সবুজ প্রমাণিত না হলে fold নয় — stale হলে নিজের পালায় Rank-1 updater সারাবে
        folds.append((base, pr))
        total += size
    return folds


def main_commit_time(repo: str) -> datetime | None:
    """বাংলা: বর্তমান main HEAD-এর committer সময়; না পেলে None (তখন stale-চিহ্ন বন্ধ — fail-safe)।"""
    try:
        raw = subprocess.check_output(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["gh", "api", f"repos/{ORG}/{repo}/commits/main", "--jq", ".commit.committer.date"],
            text=True, stderr=subprocess.PIPE, timeout=30,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        print(f"::warning::consolidation: {repo} main commit সময় আনা গেল না — stale-red শনাক্তকরণ বন্ধ ({exc})",
              file=sys.stderr)
        return None
    return _parse_ts(raw.strip())


def _gh_json(args: list[str]) -> Any:
    return json.loads(subprocess.check_output(["gh", *args], text=True, stderr=subprocess.PIPE, timeout=30))  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation


def collect_meta(repo: str, prs: list[int]) -> dict[int, dict[str, Any]]:
    meta: dict[int, dict[str, Any]] = {}
    main_since = main_commit_time(repo) if prs else None
    for pr in prs:
        try:
            row = _gh_json([
                "pr", "view", str(pr), "--repo", f"{ORG}/{repo}",
                "--json", "headRefName,headRefOid,isCrossRepository,isDraft,author,labels,statusCheckRollup",
            ])
            diff = subprocess.check_output(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
                ["gh", "pr", "diff", str(pr), "--repo", f"{ORG}/{repo}"],
                text=True, stderr=subprocess.DEVNULL, timeout=60,
            )
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            print(f"::warning::consolidation: {repo}#{pr} মেটা আনা গেল না — বাদ ({exc})", file=sys.stderr)
            continue
        meta[pr] = {
            "head": row.get("headRefName"),
            "head_sha": row.get("headRefOid"),
            "fork": bool(row.get("isCrossRepository")),
            "draft": bool(row.get("isDraft")),
            "author": (row.get("author") or {}).get("login", ""),
            "labels": [lbl.get("name") for lbl in row.get("labels") or []],
            "size": len(diff),
            "ci": ci_state(row.get("statusCheckRollup"), main_since),
        }
    return meta


def fold_branch(repo: str, base_head: str, follower_pr: int, token: str, remote: str | None = None) -> str:
    """বাংলা: follower PR head → base ব্রাঞ্চে merge + push। ফেরত: merged | noop | conflict | error।"""
    url = remote or f"https://x-access-token:{token}@github.com/{ORG}/{repo}.git"
    ident = ["-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com"]
    with tempfile.TemporaryDirectory() as tmp:
        def git(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(["git", "-C", tmp, *ident, *args], text=True, capture_output=True, timeout=300, check=False)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation

        steps = [
            ("init", "-q"),
            ("fetch", "-q", "--filter=blob:none", url,
             f"+refs/heads/{base_head}:refs/remotes/base", f"+refs/pull/{follower_pr}/head:refs/remotes/follower"),
            ("checkout", "-q", "-B", "work", "refs/remotes/base"),
        ]
        for step in steps:
            if git(*step).returncode != 0:
                return "error"
        if git("merge-base", "--is-ancestor", "refs/remotes/follower", "HEAD").returncode == 0:
            return "noop"
        _refresh_with_main(url, base_head, git)
        merge = git("merge", "--no-ff", "--no-edit", "-m",
                    f"chore(queue): consolidate #{follower_pr} into {base_head}", "refs/remotes/follower")
        if merge.returncode != 0:
            git("merge", "--abort")
            return "conflict"
        _regenerate_indexes(tmp, git)
        return "merged" if git("push", "-q", url, f"HEAD:refs/heads/{base_head}").returncode == 0 else "error"


def _refresh_with_main(url: str, base_head: str, git: Callable[..., subprocess.CompletedProcess[str]]) -> bool:
    """বাংলা (#1515 শিক্ষা): fold-এর আগে base-এ বর্তমান main merge — নইলে fold push-এর CI পুরনো base-এ
    চলে guardian-এ "behind main" লাল হয়, তারপর Rank-1 updater main merge করে আবার পুরো CI (একটি রান অপচয়)।
    এখন main + follower এক push-এ → একটি CI রান। main আনা/merge না গেলে (conflict ইত্যাদি) আগের আচরণ:
    শুধু follower fold, main-sync Rank-1 updater-এর হাতে। ফেরত: main merge হলো কিনা।"""
    if git("fetch", "-q", "--filter=blob:none", url, "+refs/heads/main:refs/remotes/main").returncode != 0:
        return False
    if git("merge-base", "--is-ancestor", "refs/remotes/main", "HEAD").returncode == 0:
        return False  # base ইতিমধ্যে up-to-date
    merged = git("merge", "--no-ff", "--no-edit", "-m", f"Merge main into {base_head} (pre-consolidation refresh)",
                 "refs/remotes/main")
    if merged.returncode != 0:
        git("merge", "--abort")
        print(f"::notice::consolidation: {base_head}-এ main merge conflict — শুধু follower fold (main-sync Rank-1 updater-এর হাতে)",
              file=sys.stderr)
        return False
    return True


def _regenerate_indexes(tmp: str, git: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """বাংলা: দুই PR-ই generated index বদলালে textual merge stale index রাখে — generator চালিয়ে কমিট।"""
    changed = False
    for generator, output in REGENERATORS:
        if not os.path.isfile(os.path.join(tmp, generator)):
            continue
        subprocess.run([sys.executable, generator], cwd=tmp, check=False, capture_output=True, timeout=180)  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
        changed |= bool(git("status", "--porcelain", "--", output).stdout.strip())
    if changed:
        git("commit", "-q", "-a", "-m", "chore(queue): regenerate generated indexes after consolidation")


def _api(method: str, path: str, payload: dict[str, Any] | None = None) -> None:
    cmd = ["gh", "api", "-X", method, path]
    subprocess.run(cmd + (["--input", "-"] if payload else []), input=json.dumps(payload) if payload else None,  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
                   text=True, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)


def _relabel(repo: str, pr: int, labels: list[str]) -> None:
    _api("PUT", f"repos/{ORG}/{repo}/issues/{pr}/labels", {"labels": labels})


def _comment(repo: str, pr: int, body: str) -> None:
    _api("POST", f"repos/{ORG}/{repo}/issues/{pr}/comments", {"body": body})


def consolidate(
    entries: list[dict[str, Any]],
    repo: str,
    *,
    dry: bool = False,
    collector: Callable[[str, list[int]], dict[int, dict[str, Any]]] = collect_meta,
    folder: Callable[[str, str, int, str], str] = fold_branch,
    max_folds: int = MAX_FOLDS_PER_RUN,
) -> dict[str, list[str]]:
    """Impure orchestration: plan → fold → close / conflict-hold। ব্যর্থতায় ক্লোজ নয় (fail-safe)।
    বাংলা: অ-Rank-1 PR-এর branch update এখানে হয় না — শুধু Rank-1 updater-এর কাজ।"""
    report: dict[str, list[str]] = {"folded": [], "conflict": [], "error": []}
    prs = [int(e["pr"]) for i, e in enumerate(entries) if i and e["repo"] == repo and e.get("status", "open") == "open"]
    if not prs:
        return report
    meta = collector(repo, prs)
    token = os.environ.get("GH_TOKEN", "")
    folds = plan_consolidation(entries, repo, meta)[:max_folds]
    for base, follower in folds:
        tag = f"{repo}#{follower}→#{base}"
        if dry:
            print(f"[dry] consolidate {tag}")
            report["folded"].append(tag)
            continue
        result = folder(repo, str(meta[base]["head"]), follower, token)
        labels = [lbl for lbl in meta[follower]["labels"] if not lbl.startswith("queue:rank-")]
        if result in ("merged", "noop"):
            _relabel(repo, follower, sorted({*labels, CONSOLIDATED_LABEL} - {FOLD_CONFLICT_LABEL, NEEDS_FIX_LABEL}))
            _comment(repo, follower, f"🔀 Auto-consolidated into #{base} (`{meta[base]['head']}`) — একক Owner Review-এর জন্য বন্ধ করা হলো।")
            _comment(repo, base, f"🔀 #{follower} এই PR-এ consolidate হয়েছে (queue auto-consolidation)।")
            _api("PATCH", f"repos/{ORG}/{repo}/pulls/{follower}", {"state": "closed"})
            report["folded"].append(tag)
        elif result == "conflict":
            if FOLD_CONFLICT_LABEL not in meta[follower]["labels"]:
                _relabel(repo, follower, sorted({*labels, NEEDS_FIX_LABEL, FOLD_CONFLICT_LABEL}))
                _comment(repo, follower, f"⚠️ #{base}-এ consolidate করতে গিয়ে merge conflict — `queue:needs-fix`। "
                                         "কনফ্লিক্ট মিটিয়ে push করলে পরের রানে স্বয়ংক্রিয়ভাবে আবার চেষ্টা হবে।")
            report["conflict"].append(tag)
        else:
            report["error"].append(tag)
    for key, items in report.items():
        if items:
            print(f"::notice::consolidation {key}: {', '.join(items)}", file=sys.stderr)
    return report
