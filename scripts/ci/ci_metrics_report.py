"""Compute CI/queue metrics for merged PRs (best-effort, fail-open).

Metrics (issue #2278):
- time_to_first_green_seconds: first successful PR CI run for the PR head lineage
- reruns_per_merge: total completed runs minus 1 (minimum 0)
- actions_minutes_per_merged_pr: sum of job observed minutes (SLE receipt style input)
- false_green_held_runs: successful runs where landing was held/not-verified
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _seconds_between(a: str | None, b: str | None) -> int | None:
    da = _parse_ts(a)
    db = _parse_ts(b)
    if not da or not db:
        return None
    delta = int((db - da).total_seconds())
    return max(delta, 0)


@dataclass
class PRMetrics:
    pr_number: int
    merged_at: str | None
    run_count: int
    reruns_per_merge: int
    first_green_at: str | None
    time_to_first_green_seconds: int | None
    actions_minutes: float
    false_green_held_runs: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "pr_number": self.pr_number,
            "merged_at": self.merged_at,
            "run_count": self.run_count,
            "reruns_per_merge": self.reruns_per_merge,
            "first_green_at": self.first_green_at,
            "time_to_first_green_seconds": self.time_to_first_green_seconds,
            "actions_minutes": self.actions_minutes,
            "false_green_held_runs": self.false_green_held_runs,
        }


def compute_pr_metrics(
    *,
    pr_number: int,
    pr_created_at: str | None,
    merged_at: str | None,
    runs: list[dict[str, Any]],
) -> PRMetrics:
    """Compute metrics from Actions workflow runs for one PR.

    `runs` items are expected to have: status, conclusion, created_at/createdAt,
    updated_at/updatedAt, run_attempt, and optionally held_not_verified (bool).
    """
    completed = [r for r in runs if (r.get("status") == "completed")]
    completed_sorted = sorted(completed, key=lambda r: str(r.get("created_at") or r.get("createdAt") or ""))
    green = [r for r in completed_sorted if r.get("conclusion") == "success"]
    first_green = green[0] if green else None
    first_green_at = (first_green.get("updated_at") or first_green.get("updatedAt") or first_green.get("created_at") or first_green.get("createdAt")) if first_green else None
    origin = pr_created_at
    ttfg = _seconds_between(origin, first_green_at) if origin and first_green_at else None

    actions_minutes = 0.0
    for r in runs:
        # allow caller to pass precomputed minutes; default 0
        try:
            actions_minutes += float(r.get("actions_minutes") or 0.0)
        except (TypeError, ValueError):
            continue

    false_green_held = sum(1 for r in green if bool(r.get("held_not_verified")))
    reruns = max(len(completed_sorted) - 1, 0)

    return PRMetrics(
        pr_number=pr_number,
        merged_at=merged_at,
        run_count=len(completed_sorted),
        reruns_per_merge=reruns,
        first_green_at=first_green_at,
        time_to_first_green_seconds=ttfg,
        actions_minutes=round(actions_minutes, 3),
        false_green_held_runs=false_green_held,
    )


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", required=True, help="JSON file with {pr_number, pr_created_at, merged_at, runs:[...]}")
    args = p.parse_args(argv)
    data = json.load(open(args.input, encoding="utf-8"))
    m = compute_pr_metrics(
        pr_number=int(data.get("pr_number") or 0),
        pr_created_at=data.get("pr_created_at"),
        merged_at=data.get("merged_at"),
        runs=list(data.get("runs") or []),
    )
    print(json.dumps(m.as_dict(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
