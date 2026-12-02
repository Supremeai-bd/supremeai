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
  কোনো নতুন workflow নয় — auto-update-open-prs জবের `sync_pr_queue_labels.py --consolidate` থেকে চলে।
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any, Callable

ORG = "Supremeai-bd"
DIFF_BUDGET = 90_000
MAX_FOLDS_PER_RUN = 5
FOLD_CONFLICT_LABEL = "queue:fold-conflict"
NEEDS_FIX_LABEL = "queue:needs-fix"
CONSOLIDATED_LABEL = "queue:consolidated"
OPT_OUT_LABEL = "queue:no-consolidate"
OTHER_HOLDS = {"hold:needs-fix", "queue:blocked"}
BOT_AUTHORS = {"dependabot", "dependabot[bot]", "app/dependabot"}


def is_excluded(meta: dict[str, Any]) -> bool:
    """Fork / Dependabot / draft / mirror bot / opt-out PR কখনো consolidate হয় না।"""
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
            base, total = pr, size
            continue
        folds.append((base, pr))
        total += size
    return folds


def _gh_json(args: list[str]) -> Any:
    return json.loads(subprocess.check_output(["gh", *args], text=True, stderr=subprocess.PIPE, timeout=30))


def collect_meta(repo: str, prs: list[int]) -> dict[int, dict[str, Any]]:
    meta: dict[int, dict[str, Any]] = {}
    for pr in prs:
        try:
            row = _gh_json([
                "pr", "view", str(pr), "--repo", f"{ORG}/{repo}",
                "--json", "headRefName,isCrossRepository,isDraft,author,labels",
            ])
            diff = subprocess.check_output(
                ["gh", "pr", "diff", str(pr), "--repo", f"{ORG}/{repo}"],
                text=True, stderr=subprocess.DEVNULL, timeout=60,
            )
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            print(f"::warning::consolidation: {repo}#{pr} মেটা আনা গেল না — বাদ ({exc})", file=sys.stderr)
            continue
        meta[pr] = {
            "head": row.get("headRefName"),
            "fork": bool(row.get("isCrossRepository")),
            "draft": bool(row.get("isDraft")),
            "author": (row.get("author") or {}).get("login", ""),
            "labels": [lbl.get("name") for lbl in row.get("labels") or []],
            "size": len(diff),
        }
    return meta


def fold_branch(repo: str, base_head: str, follower_pr: int, token: str, remote: str | None = None) -> str:
    """বাংলা: follower PR head → base ব্রাঞ্চে merge + push। ফেরত: merged | noop | conflict | error।"""
    url = remote or f"https://x-access-token:{token}@github.com/{ORG}/{repo}.git"
    ident = ["-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com"]
    with tempfile.TemporaryDirectory() as tmp:
        def git(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(["git", "-C", tmp, *ident, *args], text=True, capture_output=True, timeout=300, check=False)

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
        merge = git("merge", "--no-ff", "--no-edit", "-m",
                    f"chore(queue): consolidate #{follower_pr} into {base_head}", "refs/remotes/follower")
        if merge.returncode != 0:
            git("merge", "--abort")
            return "conflict"
        return "merged" if git("push", "-q", url, f"HEAD:refs/heads/{base_head}").returncode == 0 else "error"


def _api(method: str, path: str, payload: dict[str, Any] | None = None) -> None:
    cmd = ["gh", "api", "-X", method, path]
    subprocess.run(cmd + (["--input", "-"] if payload else []), input=json.dumps(payload) if payload else None,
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
    """Impure orchestration: plan → fold → close / conflict-hold। কিছুই ব্যর্থ হলে ক্লোজ নয় (fail-safe)।"""
    report: dict[str, list[str]] = {"folded": [], "conflict": [], "error": []}
    prs = [int(e["pr"]) for i, e in enumerate(entries) if i and e["repo"] == repo and e.get("status", "open") == "open"]
    if not prs:
        return report
    meta = collector(repo, prs)
    token = os.environ.get("GH_TOKEN", "")
    for base, follower in plan_consolidation(entries, repo, meta)[:max_folds]:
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
