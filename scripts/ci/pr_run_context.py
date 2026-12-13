#!/usr/bin/env python3
"""Normalized PR context for unified-pipeline (#2220 phase 4): one source for every job.

বাংলা — আগে ২৩টি job সরাসরি `github.event.pull_request.*` পড়ত, তাই pipeline শুধু `pull_request` event-এ PR
যাচাই করতে পারত। ধাপ ৪-এ queue controller শুধু Rank-1 head-এর জন্য PR branch-এ `workflow_dispatch`
(`pr_number` + `pr_head_sha`) চালাবে। এই script দুই পথকেই একই output-এ আনে (resolve-tier → `needs.*.outputs`):

  is_pr, pr_number, pr_head_sha, pr_base_sha, pr_head_ref, pr_base_ref, pr_same_repo, pr_draft, pr_labels,
  pr_action, tested_sha

  * `pull_request` — event payload হুবহু (API call নেই); tested_sha = GitHub-এর test merge commit (`GITHUB_SHA`)।
  * PR-mode `workflow_dispatch` — live API: PR open, live head == `pr_head_sha` == run-এর `GITHUB_SHA` (check
    run head commit-এ বসে), run-এর ref == PR branch, base main, mergeable, merge commit আছে। tested_sha = সেই
    merge commit (landing guard একই `merge_commit_sha` আবার মেলায়)। যেকোনো অমিল = exit 1 (fail-closed)।
  * অন্য সব (push/schedule/manual) — is_pr=false, tested_sha = `GITHUB_SHA`।
"""
from __future__ import annotations

import json
import os
import re
import subprocess  # nosec B404 - static gh argv only
import sys
import time
from typing import Any, Callable

try:
    from pr_ci_runs import context_notice
except ImportError:  # pragma: no cover - package import path
    from .pr_ci_runs import context_notice

Api = Callable[[str], Any]
FIELDS = ("is_pr", "pr_number", "pr_head_sha", "pr_base_sha", "pr_head_ref", "pr_base_ref", "pr_same_repo",
          "pr_draft", "pr_labels", "pr_action", "tested_sha")
SHA = re.compile(r"[0-9a-f]{40}")


class ContextError(RuntimeError):
    pass


def _flag(value: Any) -> str:
    return "true" if value else "false"


def _from_pr(pr: dict, repo: str, action: str, tested_sha: str) -> dict[str, str]:
    head, base = pr.get("head") or {}, pr.get("base") or {}
    labels = ",".join(str(item.get("name") or "") for item in pr.get("labels") or [] if isinstance(item, dict))
    return {
        "is_pr": "true", "pr_number": str(int(pr["number"])), "pr_head_sha": str(head.get("sha") or ""),
        "pr_base_sha": str(base.get("sha") or ""), "pr_head_ref": str(head.get("ref") or ""),
        "pr_base_ref": str(base.get("ref") or ""),
        "pr_same_repo": _flag(str((head.get("repo") or {}).get("full_name") or "").lower() == repo.lower()),
        "pr_draft": _flag(pr.get("draft")), "pr_labels": labels, "pr_action": action, "tested_sha": tested_sha,
    }


def not_pr(github_sha: str) -> dict[str, str]:
    return {**dict.fromkeys(FIELDS, ""), "is_pr": "false", "pr_same_repo": "false", "pr_draft": "false",
            "tested_sha": github_sha}


def failed_any(checks: dict[str, bool]) -> bool:
    return not all(checks.values())


def _merge_parents_current(repo: str, pr: dict, api: Api) -> bool:
    """বাংলা: test merge commit-এর parent হুবহু [live base branch tip, live head] কি না।

    (২০২৬-১২-১২, #2235-এ প্রমাণিত) আগে `pr["base"]["sha"]` (মerge-base) ধরা হতো।
    কিন্তু landing `--match-head-commit` দিয়ে merge করে **live main tip**-এর উপর,
    আর broker/update-branch-এর পরে GitHub-এর `base.sha` পুরোনো merge-base-ই
    থেকে যায়। ফলে merge commit-এর parent (live main) আর `base.sha` না মিলিয়ে
    প্রতিটি dispatch `merge_commit_stale`-এ fail-closed হতো — PR কখনোই CI
    চালাতে পারত না, যদিও merge commit-টি ঠিকই বর্তমান ছিল।
    এখন base-এর live ref-ই SSOT (ref পড়া না গেলে fail-closed, আগের মতোই)।
    """
    merge = str(pr.get("merge_commit_sha") or "")
    if not SHA.fullmatch(merge):
        return False
    base_ref = str((pr.get("base") or {}).get("ref") or "")
    if not base_ref:
        return False
    ref = api(f"repos/{repo}/git/ref/heads/{base_ref}") or {}
    live_base = str(((ref.get("object") or {}).get("sha")) or "")
    if not SHA.fullmatch(live_base):
        return False
    commit = api(f"repos/{repo}/commits/{merge}") or {}
    parents = [str(p.get("sha") or "") for p in commit.get("parents") or [] if isinstance(p, dict)]
    return parents == [live_base, (pr.get("head") or {}).get("sha")]


def dispatch_context(repo: str, number: str, head_sha: str, github_sha: str, github_ref: str, *, api: Api,
                     sleep: Callable[[float], None] | None = None, polls: int = 5) -> dict[str, str]:
    """বাংলা: PR-mode dispatch-এর live প্রমাণ — কোনো অমিলে ContextError (run লাল, অনুমান নয়)।"""
    if not number.isdigit() or not SHA.fullmatch(head_sha):
        raise ContextError("pr_number/pr_head_sha invalid")
    pr = api(f"repos/{repo}/pulls/{number}")
    sleep = sleep or time.sleep
    for _ in range(polls):
        # বাংলা: GitHub merge commit async হিসাব করে — mergeable অজানা বা merge commit পুরনো base-এর হলে অপেক্ষা
        if pr.get("mergeable") is not None and _merge_parents_current(repo, pr, api):
            break
        sleep(2)
        pr = api(f"repos/{repo}/pulls/{number}")
    head, base = pr.get("head") or {}, pr.get("base") or {}
    checks = {
        "pr_not_open": pr.get("state") == "open",
        "head_moved": head.get("sha") == head_sha,
        "run_not_on_pr_head": github_sha == head_sha,
        "run_not_on_pr_branch": github_ref == f"refs/heads/{head.get('ref')}",
        "not_targeting_main": base.get("ref") == "main",
        "not_same_repo": str((head.get("repo") or {}).get("full_name") or "").lower() == repo.lower(),
        "not_mergeable": pr.get("mergeable") is True and bool(SHA.fullmatch(str(pr.get("merge_commit_sha") or ""))),
    }
    if not failed_any(checks):
        checks["merge_commit_stale"] = _merge_parents_current(repo, pr, api)
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        raise ContextError(",".join(failed))
    return _from_pr(pr, repo, "dispatch", str(pr["merge_commit_sha"]))


def resolve(env: dict[str, str], *, api: Api | None = None) -> dict[str, str]:
    event, repo, sha = env.get("GITHUB_EVENT_NAME", ""), env.get("GITHUB_REPOSITORY", ""), env.get("GITHUB_SHA", "")
    if event == "pull_request":
        with open(env["GITHUB_EVENT_PATH"], encoding="utf-8") as fh:
            payload = json.load(fh)
        return _from_pr(payload["pull_request"], repo, str(payload.get("action") or ""), sha)
    number = env.get("INPUT_PR_NUMBER", "").strip()
    if event == "workflow_dispatch" and number:
        return dispatch_context(repo, number, env.get("INPUT_PR_HEAD_SHA", "").strip(), sha,
                                env.get("GITHUB_REF", ""), api=api or _gh_api)
    return not_pr(sha)


def _gh_api(path: str) -> Any:
    out = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=30, check=True)  # nosec B603 B607
    return json.loads(out.stdout)


def main() -> int:
    try:
        ctx = resolve(dict(os.environ))
    except (ContextError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"::error::PR run context unverified ({type(exc).__name__}: {exc}) — no tests or merge.")
        return 1
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
        for key in FIELDS:
            value = ctx[key].replace("\n", " ")
            fh.write(f"{key}={value}\n")
    if ctx["pr_action"] == "dispatch":
        # বাংলা (#2220 ধাপ ৪খ): dispatch run-এর `pull_requests` খালি — reuse/drain এই notice থেকেই tested base পড়ে
        print(context_notice(ctx["pr_number"], ctx["pr_head_sha"], ctx["pr_base_sha"], ctx["tested_sha"]))
    print(json.dumps({k: ctx[k] for k in ("is_pr", "pr_number", "pr_action", "tested_sha")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
