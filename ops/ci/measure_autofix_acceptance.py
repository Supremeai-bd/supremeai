#!/usr/bin/env python3
"""Tier-2 acceptance measurement — production-এ autofix PR কতটা merge হয়।

`measure_detectors.py`-এর synthetic cases (15/15) detector-এর যুক্তি যাচাই করে,
কিন্তু আসল acceptance নয়। এই script GitHub-এর সাম্প্রতিক closed PR গুলো থেকে
autofix cohort আলাদা করে merged বনাম closed-unmerged গোনে — "LLM autofix ≥60%
acceptance" gate-এর প্রমাণ এই সংখ্যা থেকে আসবে।

Cohort সংজ্ঞা (স্বচ্ছ ও বদলযোগ্য): head branch বা title-এ "autofix"
(case-insensitive) থাকলে autofix-cohort; বাকি সব closed PR baseline।
Token থাকলে (GH_TOKEN/GITHUB_TOKEN) authenticated call, না থাকলে
unauthenticated — rate-limit/network ব্যর্থ হলে status="unavailable", exit 0
(diagnostic; nightly advisory-তে gate নয়)।

Usage: python3 ops/ci/measure_autofix_acceptance.py [--json]
       [--repo owner/name] [--limit 100]
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from typing import Any

DEFAULT_REPO = "Supremeai-bd/supremeai"


def is_autofix_pr(pr: dict[str, Any]) -> bool:
    """branch বা title-এ autofix থাকলে cohort-এর সদস্য।"""
    branch = ((pr.get("head") or {}).get("ref") or "")
    title = pr.get("title") or ""
    return "autofix" in branch.lower() or "autofix" in title.lower()


def _stats(items: list[dict[str, Any]]) -> dict[str, Any]:
    merged = sum(1 for p in items if p.get("merged_at"))
    total = len(items)
    return {
        "total": total,
        "merged": merged,
        "closed_unmerged": total - merged,
        "acceptance_rate": round(merged / total, 4) if total else None,
    }


def summarize_prs(prs: list[dict[str, Any]], repo: str) -> dict[str, Any]:
    """closed PR নমুনা → cohort/baseline acceptance পরিসংখ্যান (pure)."""
    cohort = [p for p in prs if is_autofix_pr(p)]
    return {
        "schema": 1,
        "repo": repo,
        "status": "measured",
        "source": {"closed_prs_sampled": len(prs), "cohort_rule": "branch/title contains 'autofix'"},
        "autofix_cohort": _stats(cohort),
        "baseline_all_closed": _stats(prs),
        "autofix_pr_numbers": [p.get("number") for p in cohort],
    }


def fetch_closed_prs(repo: str, limit: int, timeout: int = 30) -> list[dict[str, Any]]:
    """GitHub REST থেকে সাম্প্রতিক closed PR (token থাকলে authenticated)।"""
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    url = (f"https://api.github.com/repos/{repo}/pulls?state=closed"
           f"&sort=updated&direction=desc&per_page={max(1, min(int(limit), 100))}")
    req = urllib.request.Request(url, headers={
        "User-Agent": "measure-autofix-acceptance/1.0",
        "Accept": "application/vnd.github+json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - public GitHub API
        data = json.loads(resp.read().decode("utf-8"))
    return data if isinstance(data, list) else []


def _unavailable(repo: str, reason: str) -> dict[str, Any]:
    return {"schema": 1, "repo": repo, "status": "unavailable", "reason": reason}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    ap.add_argument("--repo", default=DEFAULT_REPO, help="owner/name (default: core repo)")
    ap.add_argument("--limit", type=int, default=100, help="সাম্প্রতিক closed PR নমুনা (max 100)")
    args = ap.parse_args(argv)

    if "/" not in args.repo:
        payload = _unavailable(args.repo, "repo must be owner/name")
    else:
        try:
            payload = summarize_prs(fetch_closed_prs(args.repo, args.limit), args.repo)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            payload = _unavailable(args.repo, f"{type(exc).__name__}: {str(exc)[:160]}")

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif payload["status"] == "measured":
        cohort = payload["autofix_cohort"]
        base = payload["baseline_all_closed"]
        print(f"Autofix acceptance ({args.repo}, sampled={payload['source']['closed_prs_sampled']} closed PRs):")
        print(f"  autofix cohort: merged {cohort['merged']}/{cohort['total']} "
              f"(rate={cohort['acceptance_rate']}, closed-unmerged={cohort['closed_unmerged']})")
        print(f"  baseline (all closed): merged {base['merged']}/{base['total']} (rate={base['acceptance_rate']})")
    else:
        print(f"Autofix acceptance unavailable ({args.repo}): {payload['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
