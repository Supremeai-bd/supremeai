#!/usr/bin/env python3
"""Semantic-verifier verdict cache keyed on the PR's own diff fingerprint (#2220 phase 1).

বাংলা মন্তব্য — কেন ও কীভাবে:
  main সরলে (update-branch/rebase) high-risk PR-এর head বদলায়, কিন্তু PR-এর নিজের patch একই থাকে — তবু
  `ai_semantic_pr_verifier` আবার পুরো LLM pool ডাকত। এখন অনুমোদিত রায় PR-এ একটি bot-মন্তব্যে রাখা হয়
  (`<!-- semantic-verdict-cache {...} -->`), আর পরের রানে একই ছাপ মিললে আগের অনুমোদন বহাল — LLM call নয়।

  ছাপ = ঝুঁকিপূর্ণ ফাইলের diff-এর শুধু `diff --git` header আর +/- লাইন (hunk line number নয় — main merge-এ
  সরে) + ফাইল-তালিকা + PROMPT_VERSION (prompt বদলালে পুরনো রায় বাতিল)।

নিরাপত্তা (fail-closed):
  - শুধু **অনুমোদন** cache হয়; প্রত্যাখ্যান/unverified কখনো নয় — পরের রান আবার পূর্ণ যাচাই করে।
  - শুধু `github-actions[bot]`-এর লেখা মন্তব্য গণ্য — PR-কোড চলা কোনো job-এর issues/pull-requests write নেই
    (unified-pipeline), আর workflow বদল admin-gated; তাই মানুষ বা PR-কোড মন্তব্য জাল করতে পারে না।
  - ছাপ না মিললে, মন্তব্য পড়া/পার্স ব্যর্থ হলে → cache miss (পূর্ণ যাচাই)। store ব্যর্থ হলেও রায় অপরিবর্তিত।
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess  # nosec B404 - only for the CompletedProcess type of the injected runner
from typing import Any, Callable

MARKER = "semantic-verdict-cache"
BOT_LOGIN = "github-actions[bot]"
_DATA_RE = re.compile(r"<!-- " + re.escape(MARKER) + r" (\{.*?\}) -->", re.DOTALL)

_FP_RE = re.compile(r"[0-9a-f]{32}")
Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def fingerprint(diff: str, files: list[str], prompt_version: str) -> str:
    """বাংলা: PR-এর নিজের patch-এর ছাপ — base বদলালেও (hunk offset) একই, patch বা prompt বদলালে নতুন।"""
    own = [line for line in diff.splitlines()
           if line.startswith(("diff --git ", "+", "-")) and not line.startswith(("+++", "---"))]
    basis = json.dumps([prompt_version, sorted(set(files)), own], ensure_ascii=True)
    return hashlib.sha256(basis.encode("utf-8", "replace")).hexdigest()[:32]


def _comments(repo: str, pr: str, run: Runner) -> list[dict[str, Any]]:
    res = run(["gh", "api", f"repos/{repo}/issues/{pr}/comments?per_page=100"])
    if res.returncode != 0:
        return []
    data = json.loads(res.stdout or "[]")
    return [c for c in data if isinstance(c, dict)] if isinstance(data, list) else []


def _mine(comments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in comments
            if str((c.get("user") or {}).get("login") or "") == BOT_LOGIN and MARKER in str(c.get("body") or "")]


def lookup(repo: str, pr: str, fp: str, run: Runner) -> dict[str, Any] | None:
    """বাংলা: একই ছাপের আগের **অনুমোদিত** রায় — না পেলে/সন্দেহ হলে None (পূর্ণ যাচাই)।"""
    try:
        mine = _mine(_comments(repo, pr, run))
        match = _DATA_RE.search(str(mine[-1].get("body") or "")) if mine else None
        data = json.loads(match.group(1)) if match else None
    except (ValueError, TypeError, OSError, subprocess.SubprocessError):
        return None
    if not isinstance(data, dict) or data.get("fp") != fp or data.get("approved") is not True:
        return None
    return data


def store(repo: str, pr: str, fp: str, verdict: dict[str, Any], run: Runner) -> bool:
    """বাংলা: অনুমোদিত রায় upsert (একটিই মন্তব্য)। best-effort — ব্যর্থতা রায় বদলায় না।"""
    if verdict.get("approved") is not True:
        return False
    data = {"fp": fp, "approved": True, "prompt_version": verdict.get("prompt_version"),
            "votes": list(verdict.get("votes") or [])[:5]}
    body = (f"<!-- {MARKER} {json.dumps(data, ensure_ascii=True, separators=(',', ':'))} -->\n"
            "🛡️ **AI semantic verifier:** এই PR-এর high-risk পরিবর্তন অনুমোদিত। PR-এর নিজের diff একই থাকলে "
            "(শুধু main merge/rebase) পরের রানে আবার LLM যাচাই হবে না; diff বা prompt বদলালে আবার হবে।")
    try:
        mine = _mine(_comments(repo, pr, run))
        if mine:
            cmd = ["gh", "api", "-X", "PATCH", f"repos/{repo}/issues/comments/{mine[-1]['id']}", "-f", f"body={body}"]
        else:
            cmd = ["gh", "api", "-X", "POST", f"repos/{repo}/issues/{pr}/comments", "-f", f"body={body}"]
        return run(cmd).returncode == 0
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError):
        return False


def _gh(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)  # nosec B603 - list-argv gh


def main(argv: list[str] | None = None) -> int:
    """বাংলা: `store` — guardian (read-only) অনুমোদন দিলে আলাদা write-job ছাপটি PR-মন্তব্যে রাখে।"""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["store"])
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", ""))
    parser.add_argument("--pr", required=True)
    parser.add_argument("--fp", required=True)
    args = parser.parse_args(argv)
    if not (_FP_RE.fullmatch(args.fp) and args.pr.isdigit() and re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo)):
        print("::warning::semantic verdict cache: invalid fingerprint/PR/repo — nothing stored.")
        return 0
    stored = store(args.repo, args.pr, args.fp, {"approved": True}, _gh)
    print(f"semantic verdict cache {'stored' if stored else 'not stored (best-effort)'} for #{args.pr}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
