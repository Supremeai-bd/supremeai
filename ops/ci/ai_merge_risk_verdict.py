#!/usr/bin/env python3
"""Collective AI merge-risk verdict — tiny AI + LLM panel together decide the admin need.

Owner decision (2026-12-21): "amader tiny ai and other llm ai mile ... decide korbe
jeta merge korle regression or security issue hote pare ... sudu tokhon e admin
manually approve korar option thaka uchit."

`ai_pr_review.py` posts one PR comment whose stored base64 payload carries the
combined verdict (deterministic tiny-AI signals folded into the multi-model LLM
panel recommendation by `ai_pr_review.combine()`), the head SHA it judged, and
the final recommendation:

* **safe** — final ``MERGE`` for the CURRENT head → `owner_approval.precheck`
  skips the admin hold; the PR proceeds on green CI like any routine change.
* **risky** — ``REVIEW`` / ``CHANGES`` / ``CLOSE`` (concrete defects, panel
  dissent, security floor ≥ 40, secret/revert/CI signals) → the admin hold
  stays: manual approval is the option, only here.
* **unavailable** — no fresh verdict for this head (review not run yet, LLM
  keys missing, corrupt payload, legacy payload without head, API failure) →
  fail-closed hold, same as before this gate existed.

Nothing here writes, approves, labels, or merges; `owner_approval.precheck`
is the only caller that acts on the verdict.

Usage:
  python ops/ci/ai_merge_risk_verdict.py --pr 2638 --head <sha>
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any, Callable

# বাংলা: standalone ও package import একই sibling-path bootstrap (owner_approval ঐচ্ছিক)।
if not __package__:
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from ai_value_hold import read_data  # noqa: E402
    from gh_transport import owner_api  # type: ignore[no-redef]  # noqa: E402
else:
    from .ai_value_hold import read_data
    from .gh_transport import owner_api

SAFE_RECOMMENDATION = "MERGE"
VERDICTS = ("safe", "risky", "unavailable")
DATA_MARKER = "<!-- ai-pr-review-data:"


def _result(verdict: str, reason: str, **evidence: Any) -> dict:
    out: dict[str, Any] = {"verdict": verdict, "reason": reason}
    if evidence:
        out["evidence"] = evidence
    return out


def pr_verdict(repo: str, number: int, *, head_sha: str = "",
               api: Callable[..., Any] | None = None) -> dict:
    """Collective verdict for one PR head. Fail-closed: any doubt = unavailable."""
    call = api if api is not None else owner_api
    try:
        if not head_sha:
            pr = call(f"repos/{repo}/pulls/{number}")
            head_sha = str((pr.get("head") or {}).get("sha") or "")
        if not head_sha:
            return _result("unavailable", "head_sha_unknown")
        comments = call(f"repos/{repo}/issues/{number}/comments?per_page=100") or []
    except Exception as exc:  # noqa: BLE001 - evidence failure = fail-closed hold, never a bypass
        return _result("unavailable", f"evidence_read_failed:{type(exc).__name__}")

    # নতুনতম comment আগে: একই head-এ একাধিক রান থাকলে সর্বশেষ রায়ই প্রমাণ।
    # বাংলা মন্তব্য (P0 security): শুধুমাত্র `github-actions[bot]`-এর কমেন্টই গ্রহণযোগ্য —
    # অন্য কোনো ইউজার বা কম-অধিকারের অ্যাকাউন্ট জাল verdict কমেন্ট দিয়ে admin hold বাইপাস করতে পারবে না।
    for comment in reversed(list(comments)):
        author = str(((comment or {}).get("user") or {}).get("login") or "").strip().lower()
        if author != "github-actions[bot]":
            continue
        body = str((comment or {}).get("body") or "")
        if DATA_MARKER not in body:
            continue
        data = read_data(body)
        if not isinstance(data, dict):
            return _result("unavailable", "corrupt_review_data")
        if str(data.get("head") or "") != head_sha:
            # Legacy payloads carry no head at all — they judged an older diff.
            return _result("unavailable", "stale_review_for_head")
        final = data.get("final")
        recommendation = (str((final or {}).get("recommendation") or "").upper()
                          if isinstance(final, dict) else "")
        evidence = {"recommendation": recommendation,
                    "model": str(data.get("model") or "")}
        if recommendation == SAFE_RECOMMENDATION:
            return _result("safe", "panel_merge_no_risk", **evidence)
        if recommendation:
            return _result("risky", f"panel_{recommendation.lower()}", **evidence)
        return _result("unavailable", "final_missing")
    return _result("unavailable", "no_ai_review_for_pr")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--head", default="", help="PR head SHA (fetched when empty)")
    args = parser.parse_args(argv)
    print(json.dumps(pr_verdict(args.repo, args.pr, head_sha=args.head), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
