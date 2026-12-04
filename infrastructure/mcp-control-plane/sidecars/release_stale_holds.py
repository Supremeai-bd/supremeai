#!/usr/bin/env python3
"""
infrastructure/mcp-control-plane/sidecars/release_stale_holds.py — self-releasing review holds (Issue #1121 review).

RUNS ON
    The MCP Tower watchdog (src/lib/stale_hold_release.ts): woken by PR/CI webhooks and a
    periodic tick, so a stale hold is released minutes after its fix goes green instead of
    waiting for a 6-hourly Actions cron (owner 2026-12-04). The nightly ops-maintenance
    `stale-mutex` arm runs it once as a recovery net while the Tower is down.
    stdlib only (no `gh` binary in the Tower image); the token arrives via GH_TOKEN.

THE PROBLEM
    `hold:needs-fix` is the only human-set label that stops the landing pipeline.
    `ai-evaluate-and-approve` ("PR Landing Decision") carries
    `!contains(... 'hold:needs-fix')`, so a held PR never even reaches the
    decision job. Nothing clears the label automatically.

    That is fine while a reviewer is awake. It is a permanent deadlock when they
    are not: the fix lands on the branch, CI goes green, a second reviewer
    approves — and the PR still cannot land because a label nobody remembers to
    remove is still there. Observed live on #1121: three review points were
    fixed and verified, CI went 33/33 green, a human APPROVED, and the PR sat
    blocked on a stale label.

    A hold is not a fact about the PR; it is a statement about ONE REVISION.
    The reviewer wrote it themselves: "inspected head `94e2c443...`". That
    revision no longer exists on the branch.

THE RULE
    A hold is bound to the revision it reviewed. It releases itself when all of
    the following hold, and only then:

      1. the PR still carries `hold:needs-fix`
      2. a reviewed SHA can be recovered from the hold's own comment trail
      3. the CURRENT head SHA differs from the reviewed SHA
      4. every check on the current head has concluded, and none failed

    Anything else leaves the hold in place. If the SHA cannot be recovered, if
    any check is pending or failing, or if the head is unchanged, the hold
    stands — fail-closed, because the cost of landing an unreviewed revision is
    higher than the cost of waiting one more cycle.

WHY NOT A TIMER
    A pure "release after N hours" rule would land a revision nobody fixed,
    purely because time passed. Binding to the revision is what makes the
    release honest: the evidence that changed is exactly the evidence the
    reviewer asked for.

WHY NOT SIMPLY DELETE THE LABEL
    The label is a real signal from a human. Silently deleting it destroys
    information and would let a genuinely broken PR land. This releases it
    only against evidence, and says so in a comment so the reviewer can see
    what happened and re-hold if they disagree.

USAGE
    python infrastructure/mcp-control-plane/sidecars/release_stale_holds.py            # act
    python infrastructure/mcp-control-plane/sidecars/release_stale_holds.py --dry-run  # report only
    python infrastructure/mcp-control-plane/sidecars/release_stale_holds.py --self-test

EXIT  0 = nothing to do or all releases succeeded · 1 = a release failed · 2 = usage/IO
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

HOLD_LABEL = "hold:needs-fix"
#: The reviewer writes the revision they inspected into the hold comment.
REVIEWED_SHA_RE = re.compile(r"inspected head\s+`?([0-9a-f]{7,40})`?", re.IGNORECASE)
#: Any 40-hex token in a hold comment is a candidate; used as a fallback.
BARE_SHA_RE = re.compile(r"\b([0-9a-f]{40})\b")


@dataclass(frozen=True)
class Decision:
    """The pure outcome for one held PR — no IO, so it is testable offline."""

    release: bool
    reason: str


def decide(
    *,
    has_hold: bool,
    reviewed_sha: str | None,
    head_sha: str | None,
    checks: list[dict],
) -> Decision:
    """Decide whether a hold has gone stale. Fail-closed on every unknown.

    `checks` is the list of check-runs on the head commit, each with
    `status` and `conclusion`.
    """
    if not has_hold:
        return Decision(False, "no hold")
    if not reviewed_sha:
        return Decision(False, "hold comment carries no reviewed SHA — cannot prove staleness")
    if not head_sha:
        return Decision(False, "head SHA unavailable")
    if reviewed_sha == head_sha or head_sha.startswith(reviewed_sha) or reviewed_sha.startswith(head_sha):
        return Decision(False, f"head is still the reviewed revision ({head_sha[:8]})")
    if not checks:
        return Decision(False, "no checks reported on the head — cannot prove the fix ran")

    pending = [c for c in checks if (c.get("status") or "") != "completed"]
    if pending:
        names = ", ".join((c.get("name") or "?")[:40] for c in pending[:3])
        return Decision(False, f"{len(pending)} check(s) still running ({names})")

    failed = [
        c for c in checks
        if (c.get("conclusion") or "") not in ("success", "neutral", "skipped")
    ]
    if failed:
        names = ", ".join((c.get("name") or "?")[:40] for c in failed[:3])
        return Decision(False, f"{len(failed)} check(s) not green ({names})")

    return Decision(
        True,
        f"reviewed {reviewed_sha[:8]} -> head {head_sha[:8]}, all {len(checks)} checks green",
    )


# ── GitHub plumbing (stdlib REST; the Tower image has no `gh`) ──────────────

API = "https://api.github.com"
MAX_PAGES = 10


def _request(method: str, path: str, body: dict | None = None) -> tuple[object, dict]:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("GH_TOKEN missing")
    url = path if path.startswith("https://") else f"{API}/{path.lstrip('/')}"
    req = urllib.request.Request(
        url,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "supremeai-stale-hold-release",
            **({"Content-Type": "application/json"} if body is not None else {}),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 — fixed api.github.com host
            raw = resp.read()
            return (json.loads(raw) if raw.strip() else None), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        # Status only: response bodies are not echoed into logs.
        raise RuntimeError(f"GitHub {method} {url.split('?')[0].removeprefix(API)} -> HTTP {exc.code}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"GitHub {method} unreachable: {exc.reason}") from None


def _next_link(headers: dict) -> str | None:
    for part in (headers.get("Link") or headers.get("link") or "").split(","):
        if 'rel="next"' in part:
            return part[part.find("<") + 1:part.find(">")]
    return None


def _paged(path: str, key: str | None = None) -> list[dict]:
    """All pages, or an exception — a partial read is never treated as complete."""
    items: list[dict] = []
    url: str | None = path
    for _ in range(MAX_PAGES):
        data, headers = _request("GET", url)  # type: ignore[arg-type]
        page = (data or {}).get(key, []) if key else (data or [])
        if not isinstance(page, list):
            raise RuntimeError(f"unexpected payload for {path.split('?')[0]}")
        items.extend(page)
        url = _next_link(headers)
        if not url:
            return items
    raise RuntimeError(f"more than {MAX_PAGES} pages for {path.split('?')[0]}; refusing a partial view")


def reviewed_sha_from_comments(repo: str, pr: int) -> str | None:
    """Recover the revision the reviewer inspected, from the hold's own comment."""
    comments = [{"body": c.get("body"), "at": c.get("created_at")}
                for c in _paged(f"repos/{repo}/issues/{pr}/comments?per_page=100")]
    reviews = [{"body": r.get("body"), "at": r.get("submitted_at")}
               for r in _paged(f"repos/{repo}/pulls/{pr}/reviews?per_page=100")]
    # Newest first: the most recent hold statement is the authoritative one.
    for item in sorted(comments + reviews, key=lambda c: c.get("at") or "", reverse=True):
        body = item.get("body") or ""
        if HOLD_LABEL not in body and "hold" not in body.lower():
            continue
        m = REVIEWED_SHA_RE.search(body)
        if m:
            return m.group(1)
        m = BARE_SHA_RE.search(body)
        if m:
            return m.group(1)
    return None


def head_sha(repo: str, pr: int) -> str | None:
    data, _ = _request("GET", f"repos/{repo}/pulls/{pr}")
    return ((data or {}).get("head") or {}).get("sha")  # type: ignore[union-attr]


def head_checks(repo: str, sha: str) -> list[dict]:
    runs = _paged(f"repos/{repo}/commits/{sha}/check-runs?per_page=100", key="check_runs")
    return [{"name": r.get("name"), "status": r.get("status"), "conclusion": r.get("conclusion")} for r in runs]


def held_prs(repo: str) -> list[int]:
    label = urllib.parse.quote(HOLD_LABEL)
    issues = _paged(f"repos/{repo}/issues?state=open&labels={label}&per_page=100")
    return [i["number"] for i in issues if "pull_request" in i]


def release(repo: str, pr: int, decision: Decision, *, dry: bool) -> bool:
    body = (
        f"**Releasing `{HOLD_LABEL}` — the hold is stale.**\n\n"
        f"- Evidence: {decision.reason}\n"
        f"- The hold was written against a specific revision; that revision is no "
        f"longer the head, and every check on the current head is green.\n"
        f"- Re-apply `{HOLD_LABEL}` if you disagree — nothing else was changed.\n\n"
        f"_Automatic, by the MCP Tower stale-hold watchdog (`sidecars/release_stale_holds.py`). A hold blocks the "
        f"landing pipeline, so a stale one is a deadlock, not a safety net._"
    )
    if dry:
        print(f"    would release #{pr}: {decision.reason}")
        return True
    try:
        _request("POST", f"repos/{repo}/issues/{pr}/comments", {"body": body})
        _request("DELETE", f"repos/{repo}/issues/{pr}/labels/{urllib.parse.quote(HOLD_LABEL)}")
    except RuntimeError as exc:
        print(f"    ::error title=Stale hold release failed::#{pr}: {exc}")
        return False
    print(f"    released #{pr}: {decision.reason}")
    return True


# ── Self-test ───────────────────────────────────────────────────────────────

def self_test() -> int:
    checks: list[tuple[str, bool]] = []
    green = [{"name": "ci", "status": "completed", "conclusion": "success"}]

    def d(**kw):
        base = dict(has_hold=True, reviewed_sha="a" * 40, head_sha="b" * 40, checks=green)
        base.update(kw)
        return decide(**base)

    checks.append(("releases when head moved and CI is green", d().release is True))
    checks.append(("holds when the head is unchanged",
                   d(head_sha="a" * 40).release is False))
    checks.append(("holds on a short-form reviewed SHA match",
                   d(reviewed_sha="a" * 8, head_sha="a" * 40).release is False))
    checks.append(("holds when no reviewed SHA is recoverable",
                   d(reviewed_sha=None).release is False))
    checks.append(("holds when a check is still running",
                   d(checks=[{"name": "ci", "status": "in_progress", "conclusion": None}]).release is False))
    checks.append(("holds when a check failed",
                   d(checks=[{"name": "ci", "status": "completed", "conclusion": "failure"}]).release is False))
    checks.append(("holds when no checks reported at all", d(checks=[]).release is False))
    checks.append(("holds when there is no hold", d(has_hold=False).release is False))
    checks.append(("neutral/skipped checks do not block",
                   d(checks=[{"name": "a", "status": "completed", "conclusion": "neutral"},
                             {"name": "b", "status": "completed", "conclusion": "skipped"}]).release is True))
    checks.append(("reviewed SHA parsed from the reviewer's own wording",
                   REVIEWED_SHA_RE.search("inspected head `94e2c44316145436b00c641393b266ae93861e3f` against main")
                   .group(1) == "94e2c44316145436b00c641393b266ae93861e3f"))

    failed = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {n}")
    print(f"\n{len(checks) - len(failed)}/{len(checks)} self-test checks passed")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Release review holds whose revision is gone")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY") or "Supremeai-bd/supremeai")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        return self_test()

    try:
        prs = held_prs(args.repo)
    except (RuntimeError, json.JSONDecodeError) as exc:
        print(f"::error title=Stale-hold sweep failed::{exc}")
        return 2

    print(f"{len(prs)} PR(s) carrying {HOLD_LABEL}")
    released = failed = 0
    for pr in prs:
        try:
            head = head_sha(args.repo, pr)
            reviewed = reviewed_sha_from_comments(args.repo, pr)
            checks = head_checks(args.repo, head) if head else []
        except (RuntimeError, json.JSONDecodeError) as exc:
            print(f"    ::warning title=Sweep skipped::#{pr}: {exc}")
            continue

        decision = decide(has_hold=True, reviewed_sha=reviewed, head_sha=head, checks=checks)
        print(f"    #{pr}: {'RELEASE' if decision.release else 'keep'} — {decision.reason}")
        if decision.release:
            if release(args.repo, pr, decision, dry=args.dry_run):
                released += 1
            else:
                failed += 1

    print(f"\nreleased {released}, kept {len(prs) - released - failed}, failed {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
