"""core_workflow_dispatch.py — lightweight core -> public CI dispatch (Plan Phase 1).

The core repo stays private; its heavy PR CI (Tier 1/2 + CodeQL + AI review)
moves to the public repo's free minutes via ``core-ci-runner.yml``. This
~seconde script is the only core-side piece: it posts a
``repository_dispatch`` event (type ``core-pr-ci``) so the public runner
checks out the PR SHA at runtime with a read-only PAT and reports back via
commit statuses/artifacts. No core code ever enters the public repo's git
history from this lane, and no core secrets leave core (the public runner
sees only CORE_READ_PAT, which is scoped to this repo and read/status only).

Modes:
  --dispatch  POST the repository_dispatch event to Supremeai-bd/supremeai-public
  --check     Offline self-check (payload builder + validation); no network.

Env:
  PUBLIC_DISPATCH_TOKEN  PAT with `contents: write` on supremeai-public
                         (repository_dispatch needs write on the *target* repo).
                         Falls back to GH_TOKEN / GITHUB_TOKEN when present.
  CORE_PUBLIC_REPO       Override target repo (default Supremeai-bd/supremeai-public).

Exit: 0 on dispatch/check success, 1 on usage/validation error, 2 when no
token is configured (honest skip marker for the caller, never a fake pass).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
import urllib.error

DEFAULT_TARGET = "Supremeai-bd/supremeai-public"
EVENT_TYPE = "core-pr-ci"
_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


def build_payload(pr_number: int, sha: str, base_sha: str, head_repo: str) -> dict:
    """Validate + build the repository_dispatch payload (pure, offline-testable)."""
    if not isinstance(pr_number, int) or pr_number <= 0:
        raise ValueError(f"invalid pr_number: {pr_number!r}")
    if not _SHA_RE.match(sha or ""):
        raise ValueError(f"invalid sha: {sha!r}")
    if base_sha and not _SHA_RE.match(base_sha):
        raise ValueError(f"invalid base_sha: {base_sha!r}")
    if "/" not in (head_repo or ""):
        raise ValueError(f"invalid head_repo: {head_repo!r}")
    return {
        "event_type": EVENT_TYPE,
        "client_payload": {
            "pr_number": str(pr_number),
            "sha": sha,
            "base_sha": base_sha or "",
            "head_repo": head_repo,
        },
    }


def dispatch(token: str, target: str, payload: dict) -> int:
    """POST repository_dispatch; returns the HTTP status code."""
    body = json.dumps(payload).encode()
    req = urllib.request.Request(
        f"https://api.github.com/repos/{target}/dispatches",
        data=body, method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - fixed GitHub API host
            return resp.status
    except urllib.error.HTTPError as exc:
        print(f"dispatch failed: HTTP {exc.code} {exc.reason}", file=sys.stderr)
        return exc.code


def _resolve_token() -> str:
    for name in ("PUBLIC_DISPATCH_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
        val = os.environ.get(name, "").strip()
        if val:
            return val
    return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dispatch", action="store_true", help="POST the repository_dispatch event")
    g.add_argument("--check", action="store_true", help="Offline payload self-check (no network)")
    ap.add_argument("--pr-number", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--base-sha", default="")
    ap.add_argument("--head-repo", default="Supremeai-bd/supremeai")
    ap.add_argument("--target", default=os.environ.get("CORE_PUBLIC_REPO", DEFAULT_TARGET))
    args = ap.parse_args(argv)

    try:
        payload = build_payload(args.pr_number, args.sha, args.base_sha, args.head_repo)
    except ValueError as exc:
        print(f"payload error: {exc}", file=sys.stderr)
        return 1

    if args.check:
        print(json.dumps(payload))
        return 0

    token = _resolve_token()
    if not token:
        print("PUBLIC_DISPATCH_TOKEN not set (honest skip: dispatch not sent)", file=sys.stderr)
        return 2
    status = dispatch(token, args.target, payload)
    if status in (200, 204):
        print(f"dispatched {EVENT_TYPE} -> {args.target} for PR #{args.pr_number} @{args.sha[:12]} (HTTP {status})")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
