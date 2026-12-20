#!/usr/bin/env python3
"""Warning-only pre-push freshness check for the exact commits Git will push.

Configure SUPREMEAI_FRESHNESS_BASE_REMOTE explicitly. The base branch defaults
explicitly to ``main`` and can be overridden with SUPREMEAI_FRESHNESS_BASE_BRANCH.
Missing configuration, fetch errors, shallow history, and unknown ancestry are
reported as unknown; this tool never blocks a push or rewrites history.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404 - static git argv, shell=False
import sys
from typing import Sequence

# বাংলা: পরম পথে git (shutil.which) — PATH-হাইজ্যাক ও B607 দুটোই বন্ধ; না মিললে নাম-ফলব্যাক।
_GIT = shutil.which("git") or "git"

ZERO_SHA = re.compile(r"^0+$")
SAFE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
FETCH_TIMEOUT_SECONDS = 12


def parse_push_refs(text: str) -> list[tuple[str, str, str, str]]:
    """Parse Git's four-column pre-push protocol without consulting HEAD."""
    refs = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 4:
            refs.append(tuple(parts))
    return refs


def _git(args: Sequence[str], *, timeout: int = FETCH_TIMEOUT_SECONDS) -> tuple[int, str]:
    try:
        result = subprocess.run(  # nosec B603 - static list-argv git read, shell=False
            [_GIT, *args], capture_output=True, text=True, check=False, timeout=timeout
        )
    except (OSError, subprocess.TimeoutExpired):
        return 124, ""
    return result.returncode, result.stdout.strip()


def _eligible_refs(refs: list[tuple[str, str, str, str]], base_branch: str) -> list[tuple[str, str]]:
    eligible = []
    protected = {"main", "master", base_branch}
    for _local_ref, local_sha, remote_ref, _remote_sha in refs:
        if not remote_ref.startswith("refs/heads/") or ZERO_SHA.fullmatch(local_sha):
            continue  # tags, deletion pushes, and non-branch refs are out of scope
        branch = remote_ref.removeprefix("refs/heads/")
        if branch in protected:
            continue  # direct protected-branch pushes use their existing controls
        eligible.append((branch, local_sha))
    return eligible


def check_push(
    text: str,
    *,
    push_remote: str,
    base_remote: str | None,
    base_branch: str = "main",
    push_url: str | None = None,
) -> int:
    """Emit freshness warnings only. Always returns zero for safe hook chaining."""
    refs = parse_push_refs(text)
    if not refs:
        print("[branch-freshness] status=unknown reason=no_valid_push_refs")
        return 0
    if not SAFE_REF.fullmatch(base_branch) or not SAFE_REF.fullmatch(push_remote):
        print("[branch-freshness] status=unknown reason=invalid_remote_or_base_configuration")
        return 0
    relevant = _eligible_refs(refs, base_branch)
    if not relevant:
        print("[branch-freshness] status=skipped reason=no_relevant_branch_push")
        return 0
    if len(relevant) > 1:
        print("[branch-freshness] status=unknown reason=multiple_ref_base_policy_not_proven")
        return 0
    if push_url is not None:
        configured_code, configured_url = _git(["remote", "get-url", "--push", push_remote])
        if configured_code != 0 or configured_url != push_url:
            print("[branch-freshness] status=unknown reason=push_remote_mapping_unverified")
            return 0
    if not base_remote:
        print(
            "[branch-freshness] status=unknown reason=base_remote_not_configured; "
            "set SUPREMEAI_FRESHNESS_BASE_REMOTE (no remote was assumed)"
        )
        return 0
    if not SAFE_REF.fullmatch(base_remote):
        print("[branch-freshness] status=unknown reason=invalid_base_remote")
        return 0

    shallow_code, shallow = _git(["rev-parse", "--is-shallow-repository"])
    if shallow_code != 0 or shallow == "true":
        print("[branch-freshness] status=unknown reason=shallow_or_unavailable_history")
        return 0
    refspec = f"+refs/heads/{base_branch}:refs/remotes/{base_remote}/{base_branch}"
    fetch_code, _ = _git(
        ["fetch", "--quiet", "--no-tags", "--no-recurse-submodules", base_remote, refspec],
        timeout=FETCH_TIMEOUT_SECONDS,
    )
    if fetch_code != 0:
        print("[branch-freshness] status=unknown reason=base_fetch_failed_or_timed_out")
        return 0

    base_ref = f"refs/remotes/{base_remote}/{base_branch}"
    for branch, pushed_sha in relevant:
        base_exists, _ = _git(["cat-file", "-e", f"{base_ref}^{{commit}}"])
        pushed_exists, _ = _git(["cat-file", "-e", f"{pushed_sha}^{{commit}}"])
        if base_exists != 0 or pushed_exists != 0:
            print(
                f"[branch-freshness] status=unknown branch={branch} pushed_sha={pushed_sha[:8]} "
                "reason=commit_object_missing"
            )
            continue
        code, _ = _git(["merge-base", "--is-ancestor", base_ref, pushed_sha])
        if code == 0:
            print(f"[branch-freshness] status=fresh branch={branch} pushed_sha={pushed_sha[:8]}")
        elif code == 1:
            reverse_code, _ = _git(["merge-base", "--is-ancestor", pushed_sha, base_ref])
            status = "behind" if reverse_code == 0 else "diverged" if reverse_code == 1 else "unknown"
            reason = "" if status != "unknown" else " reason=ancestry_unavailable"
            print(
                f"[branch-freshness] status={status} branch={branch} "
                f"pushed_sha={pushed_sha[:8]} base={base_remote}/{base_branch}{reason}; "
                f"review with `git fetch {base_remote} {base_branch}` and, if appropriate, "
                f"`git rebase {base_remote}/{base_branch}` (save uncommitted work first)"
            )
        else:
            print(
                f"[branch-freshness] status=unknown branch={branch} pushed_sha={pushed_sha[:8]} "
                "reason=ancestry_unavailable"
            )
    return 0


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Warning-only PR branch freshness check")
    parser.add_argument("--push-remote", required=True)
    parser.add_argument("--push-url", required=True)
    args = parser.parse_args(argv)
    # URLs are used only for equality verification and are never logged.
    configured_remote = os.environ.get("SUPREMEAI_FRESHNESS_BASE_REMOTE")
    if configured_remote is None:
        code, value = _git(["config", "--get", "supremeai.freshnessBaseRemote"])
        configured_remote = value if code == 0 else None
    configured_branch = os.environ.get("SUPREMEAI_FRESHNESS_BASE_BRANCH")
    if configured_branch is None:
        code, value = _git(["config", "--get", "supremeai.freshnessBaseBranch"])
        configured_branch = value if code == 0 else "main"
    return check_push(
        sys.stdin.read(),
        push_remote=args.push_remote,
        push_url=args.push_url,
        base_remote=configured_remote,
        base_branch=configured_branch,
    )


if __name__ == "__main__":
    raise SystemExit(main())
