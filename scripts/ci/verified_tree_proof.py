#!/usr/bin/env python3
"""Verified-tree proof: skip main-push re-verification when the merged tree is the tested tree.

বাংলা (#2220 ধাপ ০+২): Rank-1 PR-এর merge commit (GitHub-এর test merge, `github.sha`)-এ fatal, guardian,
fast, runtime, heavy, CodeQL, governance, edge সবই সবুজ হয়ে তবেই `merge-verified-pr` চলে। recheck নিশ্চিত করে
merge-এর মুহূর্তে base বদলায়নি, তাই squash commit-এর tree == পরীক্ষিত merge commit-এর tree। তবু main push-এ
fatal/syntax-gov/edge একই tree আবার চালাত (প্রতি push-এ ~২.৩ runner-মিনিট, deploy-এর আগে ~১.৩ মিনিট দেরি)।

প্রমাণ-পথ (কোনো commit message/trailer বা PR comment নয়):
  * `merge-verified-pr` merge-এর ঠিক আগে artifact `verified-tree-<tree-sha>` আপলোড করে (tree = পরীক্ষিত
    merge commit-এর tree, GitHub API থেকে)।
  * main push-এ `resolve-execution-tier` এই script চালায়: `HEAD^{tree}` নামের artifact খোঁজে, আর মানে তখনই
    যখন সেটি এই repo-রই (fork নয়) `unified-pipeline.yml`-এর `pull_request` run থেকে এসেছে ও মেয়াদ শেষ হয়নি।
  * মিললে `verified_tree=true` → push-এ fatal/syntax-gov/edge/guardian skip। না মিললে (সরাসরি push, UI merge,
    revert, admin bypass, expired artifact, যেকোনো API ত্রুটি) → `false` → সব gate আগের মতো চলে (fail-closed:
    অজানা কখনো skip নয়)। deploy এখন সেই gate-গুলোর ফলও মানে (`cd-deploy`), তাই অপ্রমাণিত tree আর deploy হয় না।
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable

Api = Callable[[str], Any]
try:
    from pr_ci_runs import is_pr_run
except ImportError:  # pragma: no cover - package import path
    from .pr_ci_runs import is_pr_run

PREFIX = "verified-tree-"
WORKFLOW_PATH = ".github/workflows/unified-pipeline.yml"
_SHA = re.compile(r"[0-9a-f]{40}")


def artifact_name(tree_sha: str) -> str:
    """বাংলা: tree SHA → artifact নাম; ভুল SHA হলে ValueError (খালি নাম কখনো নয়)।"""
    if not _SHA.fullmatch(tree_sha or ""):
        raise ValueError(f"not a tree sha: {tree_sha!r}")
    return PREFIX + tree_sha


def decide(repo: str, tree_sha: str, *, api: Api) -> dict:
    """বাংলা: {"verified": bool, "reason": str, ...}। যেকোনো প্রমাণ-ঘাটতি = verified False।"""
    try:
        name = artifact_name(tree_sha)
    except ValueError:
        return {"verified": False, "reason": "bad_tree_sha"}
    listing = api(f"repos/{repo}/actions/artifacts?name={name}&per_page=10")
    artifacts = listing.get("artifacts") if isinstance(listing, dict) else None
    if not isinstance(artifacts, list) or not artifacts:
        return {"verified": False, "reason": "no_verified_tree_artifact"}
    for item in artifacts:
        run = item.get("workflow_run") or {}
        if item.get("name") != name or item.get("expired"):
            continue
        if not run.get("id") or run.get("repository_id") != run.get("head_repository_id"):
            continue  # বাংলা: fork PR-এর run কখনো প্রমাণ নয়
        detail = api(f"repos/{repo}/actions/runs/{int(run['id'])}")
        if not isinstance(detail, dict):
            continue
        # বাংলা (#2220 ধাপ ৪খ): PR CI = PR-mode dispatch run (`PR CI #<n> · <head>`) বা পুরনো pull_request run
        if detail.get("path") != WORKFLOW_PATH or not is_pr_run(detail):
            continue
        return {"verified": True, "reason": "tested_tree_landed", "run_id": int(run["id"]),
                "head_sha": str(run.get("head_sha") or "")}
    return {"verified": False, "reason": "no_trusted_verified_tree_artifact"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
    parser.add_argument("--tree", required=True, help="HEAD^{tree} of the pushed main commit")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from gh_transport import owner_api

        verdict = decide(args.repo, args.tree, api=owner_api)
    except Exception as exc:  # বাংলা: fail-closed — প্রমাণ-ত্রুটি মানে পূর্ণ পুনঃযাচাই, কখনো skip নয়
        verdict = {"verified": False, "reason": f"evidence_error_{type(exc).__name__}"}
    out = os.getenv("GITHUB_OUTPUT")
    line = f"verified_tree={'true' if verdict['verified'] else 'false'}\n"
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(line)
    print(f"::notice::verified-tree proof: {verdict}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
