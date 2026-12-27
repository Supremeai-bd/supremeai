#!/usr/bin/env python3
"""Fail-closed freshness gate for the native PR auto-merge lane.

Before enabling auto-merge, compare the tested PR head with the live ``main`` ref.
If the PR is behind or diverged, update its branch and require a new ``ci-pr.yml``
run on the resulting head. This invocation always reports ``fresh=false`` after an
update, so it can never enable auto-merge using checks from the old head.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from typing import Any, Callable
from urllib.parse import urlencode

# Shared bootstrap keeps both direct CLI runs and ``python -m`` imports safe.
if __package__ in (None, ""):
    import _repo_bootstrap  # noqa: F401
else:
    from ops.ci import _repo_bootstrap  # noqa: F401

from ops.ci.gh_transport import GitHubAPIError, owner_api

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
WORKFLOW_FILE = "ci-pr.yml"
DEFAULT_POLLS = 8
DEFAULT_POLL_INTERVAL_SECONDS = 3
DEFAULT_API_RETRIES = 3
DEFAULT_API_RETRY_BACKOFF_SECONDS = 2.0

Api = Callable[..., Any]
Sleep = Callable[[float], None]


def _is_non_transient_api_error(exc: GitHubAPIError) -> bool:
    """বাংলা মন্তব্য: 401/403/404/422 (rate_limited ছাড়া) ক্ষণস্থায়ী নয় — রিট্রাই করলে শুধু সময় নষ্ট।"""
    msg = str(exc)
    if "reason=rate_limited" in msg:
        return False
    return any(f"status={code}" in msg for code in (400, 401, 403, 404, 422))


def _owner_api_with_update_token(*args: str, payload: dict | None = None) -> Any:
    """Call the update endpoint with the optional PAT, restoring the read token after."""
    token = os.environ.get("PR_UPDATE_TOKEN", "")
    if not token:
        raise FreshnessError("SELF_HEAL_PAT/SYNC_PAT is required to update a behind PR branch")
    fallback = os.environ.get("PR_UPDATE_FALLBACK_TOKEN", "")
    previous = os.environ.get("GH_TOKEN")
    os.environ["GH_TOKEN"] = token
    try:
        return owner_api(*args, payload=payload)
    except GitHubAPIError as exc:
        if fallback and fallback != token and ("status=401" in str(exc) or "status=403" in str(exc)) and "reason=rate_limited" not in str(exc):
            os.environ["GH_TOKEN"] = fallback
            return owner_api(*args, payload=payload)
        raise
    finally:
        if previous is None:
            os.environ.pop("GH_TOKEN", None)
        else:
            os.environ["GH_TOKEN"] = previous


class FreshnessError(RuntimeError):
    """Freshness, branch update, or fresh-run evidence was missing or ambiguous."""


def _sha(value: Any, label: str) -> str:
    text = str(value or "")
    if not SHA_RE.fullmatch(text):
        raise FreshnessError(f"{label} is missing or is not a full commit SHA")
    return text


def _pr_facts(payload: Any, repo: str, number: int, base_branch: str) -> dict[str, str]:
    if not isinstance(payload, dict):
        raise FreshnessError("GitHub returned no pull request record")
    if type(payload.get("number")) is not int or payload["number"] != number:
        raise FreshnessError("GitHub returned a different pull request than requested")
    if payload.get("state") != "open" or payload.get("draft") is not False:
        raise FreshnessError("pull request is not open and ready for review")
    base = payload.get("base")
    head = payload.get("head")
    if not isinstance(base, dict) or not isinstance(head, dict):
        raise FreshnessError("pull request base/head metadata is missing")
    if str(base.get("ref") or "") != base_branch:
        raise FreshnessError(f"pull request base is not {base_branch}")
    base_repo = base.get("repo")
    head_repo = head.get("repo")
    if not isinstance(base_repo, dict) or not isinstance(head_repo, dict):
        raise FreshnessError("pull request base/head repository metadata is missing")
    if str(base_repo.get("full_name") or "").lower() != repo.lower():
        raise FreshnessError("pull request base repository does not match this workflow repository")
    if str(head_repo.get("full_name") or "").lower() != repo.lower():
        raise FreshnessError("fork pull requests cannot use the trusted auto-merge lane")
    head_ref = str(head.get("ref") or "")
    if not head_ref:
        raise FreshnessError("pull request head branch is missing")
    return {
        "head_sha": _sha(head.get("sha"), "pull request head"),
        "head_ref": head_ref,
        "base_sha": _sha(base.get("sha"), "pull request base"),
    }


def _latest_base_sha(repo: str, base_branch: str, *, api: Api) -> str:
    ref = api(f"repos/{repo}/git/ref/heads/{base_branch}")
    if not isinstance(ref, dict):
        raise FreshnessError("could not read the live base branch ref")
    target = ref.get("object")
    if not isinstance(target, dict) or target.get("type") != "commit":
        raise FreshnessError("live base ref did not resolve to a commit")
    return _sha(target.get("sha"), "live base branch")


def _is_fresh(repo: str, base_sha: str, head_sha: str, *, api: Api) -> bool:
    comparison = api(f"repos/{repo}/compare/{base_sha}...{head_sha}")
    if not isinstance(comparison, dict):
        raise FreshnessError("GitHub returned no base/head comparison")
    base_commit = comparison.get("base_commit")
    if not isinstance(base_commit, dict) or base_commit.get("sha") != base_sha:
        raise FreshnessError("comparison did not confirm the latest main commit")
    status = str(comparison.get("status") or "").lower()
    ahead_by, behind_by = comparison.get("ahead_by"), comparison.get("behind_by")
    if type(ahead_by) is not int or type(behind_by) is not int or ahead_by < 0 or behind_by < 0:
        raise FreshnessError("comparison commit counts are missing or invalid")
    if status == "identical" and ahead_by == 0 and behind_by == 0:
        return True
    if status == "ahead" and ahead_by > 0 and behind_by == 0:
        return True
    if status == "behind" and ahead_by == 0 and behind_by > 0:
        return False
    if status == "diverged" and ahead_by > 0 and behind_by > 0:
        return False
    raise FreshnessError(f"unrecognized or inconsistent GitHub comparison status: {status or 'unknown'}")


def _run_for_updated_head(repo: str, number: int, head_sha: str, *, api: Api) -> dict[str, Any] | None:
    query = urlencode({"event": "pull_request", "head_sha": head_sha, "per_page": 100})
    path = f"repos/{repo}/actions/workflows/{WORKFLOW_FILE}/runs?{query}"
    payload = api(path)
    runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
    for run in runs or []:
        if not isinstance(run, dict):
            continue
        if run.get("event") != "pull_request" or run.get("head_sha") != head_sha:
            continue
        prs = run.get("pull_requests")
        if isinstance(prs, list) and any(
            isinstance(item, dict) and int(item.get("number") or 0) == number for item in prs
        ):
            return run
    return None


def ensure_fresh_or_update(
    repo: str,
    number: int,
    expected_head_sha: str,
    *,
    base_branch: str = "main",
    api: Api = owner_api,
    update_api: Api | None = None,
    sleep: Sleep = time.sleep,
    polls: int = DEFAULT_POLLS,
    poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
) -> dict[str, Any]:
    """Return fresh evidence or update the branch and prove new CI was queued.

    ``fresh`` is true only when the exact head whose CI just passed already contains
    the current base. An update is a successful action but deliberately returns
    ``fresh=false``; only the subsequent pull_request run may enable auto-merge.
    """
    if not re.fullmatch(r"[^/]+/[^/]+", repo or ""):
        raise FreshnessError("repository must be an owner/name pair")
    if number <= 0:
        raise FreshnessError("pull request number must be positive")
    expected_head_sha = _sha(expected_head_sha, "tested PR head")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", base_branch or ""):
        raise FreshnessError("base branch name is invalid")

    pr_payload = api(f"repos/{repo}/pulls/{number}")
    if (
        isinstance(pr_payload, dict)
        and type(pr_payload.get("number")) is int
        and pr_payload["number"] == number
        and (pr_payload.get("merged") is True or bool(pr_payload.get("merged_at")))
    ):
        print(f"::notice::PR #{number} is already merged; skipping freshness block.")
        return {"fresh": False, "updated": False, "merged": True, "head_sha": expected_head_sha, "run_id": None}

    facts = _pr_facts(pr_payload, repo, number, base_branch)
    if facts["head_sha"] != expected_head_sha:
        raise FreshnessError("PR head moved after CI started; this run cannot authorize auto-merge")

    base_sha = _latest_base_sha(repo, base_branch, api=api)
    if _is_fresh(repo, base_sha, expected_head_sha, api=api):
        return {"fresh": True, "updated": False, "head_sha": expected_head_sha, "run_id": None}

    # Do not use GITHUB_TOKEN here: its branch update does not trigger a fresh PR
    # workflow run. Use the configured owner/SYNC PAT for this one write only; the
    # expected-head precondition prevents updating a branch that changed mid-run.
    writer = update_api or api
    writer("-X", "PUT", f"repos/{repo}/pulls/{number}/update-branch",
           payload={"expected_head_sha": expected_head_sha})

    updated_facts: dict[str, str] | None = None
    for attempt in range(max(1, polls)):
        candidate = _pr_facts(api(f"repos/{repo}/pulls/{number}"), repo, number, base_branch)
        if candidate["head_sha"] != expected_head_sha:
            updated_facts = candidate
            break
        if attempt + 1 < max(1, polls):
            sleep(poll_interval_seconds)
    if updated_facts is None:
        raise FreshnessError("branch update was accepted but did not produce a new PR head")

    new_base_sha = _latest_base_sha(repo, base_branch, api=api)
    if not _is_fresh(repo, new_base_sha, updated_facts["head_sha"], api=api):
        raise FreshnessError("updated PR head is still behind/diverged from the latest base")

    # A successful update response is not proof that fresh CI started. Confirm a
    # new pull_request run exists on the updated head before ending without merging.
    fresh_run: dict[str, Any] | None = None
    for attempt in range(max(1, polls)):
        fresh_run = _run_for_updated_head(repo, number, updated_facts["head_sha"], api=api)
        if fresh_run is not None:
            break
        if attempt + 1 < max(1, polls):
            sleep(poll_interval_seconds)
    if fresh_run is None:
        raise FreshnessError("branch was updated, but no fresh ci-pr.yml run is visible on the new head")
    run_id = fresh_run.get("id")
    if type(run_id) is not int or run_id <= 0:
        raise FreshnessError("fresh ci-pr.yml run has no valid run ID")

    return {
        "fresh": False,
        "updated": True,
        "head_sha": updated_facts["head_sha"],
        "run_id": run_id,
    }


def _write_outputs(result: dict[str, Any]) -> None:
    values = {
        "fresh": "true" if result["fresh"] else "false",
        "updated": "true" if result["updated"] else "false",
        "head_sha": result["head_sha"],
        "run_id": str(result.get("run_id") or ""),
    }
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as stream:
            stream.writelines(f"{name}={value}\n" for name, value in values.items())
    else:
        print(json.dumps(values, sort_keys=True))


def _run_with_transient_retry(
    fn: Callable[[], dict[str, Any]],
    *,
    retries: int = DEFAULT_API_RETRIES,
    backoff_seconds: float = DEFAULT_API_RETRY_BACKOFF_SECONDS,
    sleep: Sleep = time.sleep,
) -> dict[str, Any]:
    """Retry transient GitHubAPIError with bounded backoff; FreshnessError fails closed immediately."""
    attempts = max(1, retries)
    for attempt in range(attempts):
        try:
            return fn()
        except GitHubAPIError as exc:
            if attempt + 1 >= attempts or _is_non_transient_api_error(exc):
                raise
            delay = backoff_seconds * (2 ** attempt)
            print(
                f"::warning::Transient GitHubAPIError during PR freshness check "
                f"(attempt {attempt + 1}/{attempts}; {exc}); retrying in {delay:.1f}s.",
                flush=True,
            )
            sleep(delay)
    raise AssertionError("unreachable")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr-number", required=True, type=int)
    parser.add_argument("--expected-head", required=True)
    parser.add_argument("--base-branch", default="main")
    args = parser.parse_args(argv)

    if not os.environ.get("GH_TOKEN"):
        print("::error::PR freshness gate has no GitHub read token; auto-merge is blocked.")
        return 1
    try:
        result = _run_with_transient_retry(
            lambda: ensure_fresh_or_update(
                args.repo,
                args.pr_number,
                args.expected_head,
                base_branch=args.base_branch,
                update_api=_owner_api_with_update_token,
            )
        )
    except Exception as exc:  # fail closed; GitHubAPIError already strips body/tokens
        reason = str(exc) if isinstance(exc, (FreshnessError, GitHubAPIError)) else type(exc).__name__
        print(f"::error::PR branch freshness could not be confirmed ({reason}); auto-merge is blocked.")
        return 1

    _write_outputs(result)
    if result["fresh"]:
        print(f"::notice::PR #{args.pr_number} head {result['head_sha'][:12]} contains the latest {args.base_branch}.")
    else:
        print(
            f"::notice::PR #{args.pr_number} was updated to {result['head_sha'][:12]}; "
            f"fresh ci-pr.yml run {result.get('run_id')} is required before auto-merge."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
