#!/usr/bin/env python3
"""Retry a CI-failed PR only when something could actually change the result (owner rule, 2026-12-11).

বাংলা: আগে প্রতি main push-এ `--recover-stale-ci` **প্রত্যেক** `hold:ci-failed` PR-এ update-branch করত — main-এ যা-ই
merge হোক। ফলে PR-এর নিজের দোষে লাল (#2129: orphan guard) PR প্রতি main merge-এ পূর্ণ CI চালাত, label
`hold:ci-failed` ↔ `queue:rank-N` দুলত, আবার লাল হতো। মালিকের নিয়ম: নতুন PR commit বা এমন main পরিবর্তন ছাড়া
— যাতে ফল বদলানোর সম্ভাবনা আছে — rerun নয়।

main-এর নতুন পরিবর্তন (Δmain = PR-এর merge-base → main) retry-র কারণ হয় যদি:
  1. **overlap** — একই ফাইল দুদিকেই বদলেছে;
  2. **env** — dependency/test-infra (requirements, lockfile, conftest, pytest.ini, Dockerfile …) বদলেছে;
  3. **failure path** — লাল check-এর annotation যে ফাইল দেখায়, Δmain সেটা বদলেছে;
  4. **interaction** — Python import বা নাম-reference দিয়ে Δmain ↔ ΔPR যুক্ত (base_refresh_reuse.classify-র একই নিয়ম;
     শুধু "shared CI ফোল্ডার" ছোঁয়া একা কারণ নয় — এই repo-তে প্রায় প্রতিটি merge সেখানে হাত দেয়);
  5. **unproven** — প্রমাণ জোগাড় করা যায়নি (API cap/ত্রুটি) → আগের মতোই retry (PR আটকে থাকবে না)।
disjoint হলে কিছুই নয় — PR লাল থাকে, author-এর নতুন push বা প্রাসঙ্গিক main পরিবর্তনের অপেক্ষায়।
infra-flake rerun আলাদা (bounded_pr_recovery, প্রতি SHA সর্বোচ্চ ১)।
"""

from __future__ import annotations

import fnmatch
import posixpath
from typing import Any, Callable

try:
    from . import base_refresh_reuse as reuse
except ImportError:
    import base_refresh_reuse as reuse  # type: ignore[no-redef]

Api = Callable[[str], Any]
MAX_ANNOTATED_RUNS = 6


def _env_change(path: str) -> bool:
    name = posixpath.basename(path)
    return any(fnmatch.fnmatch(name, pattern) for pattern in reuse.SHARED_BASENAMES)


def failure_paths(repo: str, head_sha: str, api: Api) -> set[str]:
    """বাংলা: head-এর লাল check-run-গুলোর annotation-এ দেখানো ফাইল।"""
    data = api(f"repos/{repo}/commits/{head_sha}/check-runs?filter=latest&per_page=100") or {}
    failed = [run for run in data.get("check_runs") or [] if run.get("conclusion") in ("failure", "timed_out")]
    paths: set[str] = set()
    for run in failed[:MAX_ANNOTATED_RUNS]:
        for note in api(f"repos/{repo}/check-runs/{run['id']}/annotations?per_page=50") or []:
            path = str((note or {}).get("path") or "")
            if path and path != ".github" and not path.startswith(".github/workflows/"):
                paths.add(path)
    return paths


def retry_reason(repo: str, head_sha: str, main_sha: str, *, api: Api) -> tuple[bool, str]:
    """বাংলা: (retry?, কারণ)। শুধু পড়ে — কোনো লেখা নয়।"""
    try:
        main_files = reuse._compare(repo, head_sha, main_sha, api)  # merge-base → main
        if not main_files:
            return False, "main_unchanged"
        pr_files = reuse._compare(repo, main_sha, head_sha, api)  # merge-base → PR head
        main_paths, pr_paths = reuse._paths(main_files), reuse._paths(pr_files)
        if overlap := sorted(main_paths & pr_paths):
            return True, f"overlap:{overlap[0]}"
        if env := sorted(p for p in main_paths if _env_change(p)):
            return True, f"env:{env[0]}"
        if hit := sorted(main_paths & failure_paths(repo, head_sha, api)):
            return True, f"failure_path:{hit[0]}"
        if len(pr_files) > reuse.MAX_PR_FILES or len(main_files) > reuse.MAX_MAIN_FILES:
            return True, "unproven:delta_too_large"
        wanted = [(f, head_sha) for f in pr_files] + [(f, main_sha) for f in main_files]
        if len(wanted) > reuse.MAX_CONTENT_READS:
            return True, "unproven:too_many_files"
        contents = {str(f["filename"]): reuse._content(repo, str(f["filename"]), ref, api)
                    for f, ref in wanted if f.get("status") != "removed"}
        # বাংলা: shared-ফোল্ডার নিয়ম এখানে কারণ নয় — শুধু import/reference মিথস্ক্রিয়া (registry/json-ও পড়া হয়)
        disjoint, why = reuse.classify(pr_files, main_files, contents, shared_rule=False)
        if disjoint:
            return False, f"no_relevant_main_change:{why}"
        return True, why
    except reuse.Unproven as exc:
        return True, f"unproven:{exc}"
    except Exception as exc:  # noqa: BLE001 - evidence failure keeps the old behaviour (retry), never a merge
        return True, f"evidence_unavailable:{type(exc).__name__}"
