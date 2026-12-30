#!/usr/bin/env python3
"""Evaluate runner availability and compute the execution target for CI/CD and Audits.

Evaluation logic (4-Tier SSOT per docs/PR_TO_PRODUCTION_LIFECYCLE.md):
  - Priority 1: Local PC online -> 'local-self-hosted' (0 cloud/render mins)
  - Priority 2: Local offline + Render quota > 50m remaining -> 'render-ci-runner'
  - Priority 3: Local offline + Render CI worker busy but quota < 450m used -> 'github-ubuntu-render-backend'
  - Priority 4: Local offline + Render quota exhausted (>= 450m used) -> 'github-ubuntu-emergency'

Pull requests are not eligible for the persistent personal runner. Render
quota is unknown without an authoritative source, so the active cloud path
is Priority 3. Do not probe the dormant CI runner when quota is unknown.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from http.client import HTTPException
from pathlib import Path

# Reuse the canonical local-runner probe to avoid code duplication (Zero-Recurrence Invariant).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_opportunistic_audit import is_local_runner_online

PROBE_TIMEOUT_S = 4.0
QUOTA_UNKNOWN_REMAINING = 0.0  # sentinel only; never compare when known=False
RENDER_FREE_MONTHLY_LIMIT_MINS = 500.0  # Render free tier monthly build minutes
RENDER_QUOTA_REMAINING_P2_MINS = 50.0  # min remaining minutes required to select Priority 2 (render-ci-runner)
RENDER_QUOTA_MAX_USED_P3_MINS = 450.0  # max used minutes to still allow Priority 3 (github-ubuntu-render-backend)


def get_render_quota_remaining() -> tuple[float, bool]:
    """Return (remaining_minutes, known). known=False always — Render has no public billing/usage API."""
    return QUOTA_UNKNOWN_REMAINING, False


def is_render_ci_worker_available() -> bool:
    """Render CI runner is retired."""
    return False


def resolve_tier() -> str:
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    if event not in {"pull_request", "pull_request_target"} and os.environ.get("ALLOW_LOCAL_CI", "true") == "true":
        try:
            if is_local_runner_online():
                return "local-self-hosted"
        except Exception as exc:  # noqa: BLE001 — probe ব্যর্থ হলেও cloud fallback চালাতে হবে
            print(f"::warning::Local runner probe error ({exc}); continuing to cloud tiers", file=sys.stderr)

    remaining, quota_known = get_render_quota_remaining()
    if not quota_known:
        return "github-ubuntu-render-backend"
    if RENDER_FREE_MONTHLY_LIMIT_MINS - remaining < RENDER_QUOTA_MAX_USED_P3_MINS:
        return "github-ubuntu-render-backend"
    return "github-ubuntu-emergency"


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in raw
    tier = resolve_tier()
    print(f"SELECTED_EXECUTION_TIER={tier}", file=sys.stderr if as_json else sys.stdout)

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"execution_tier={tier}\n")
            f.write(f"is_local_online={'true' if tier == 'local-self-hosted' else 'false'}\n")
            f.write(f"render_quota_exhausted={'true' if tier == 'github-ubuntu-emergency' else 'false'}\n")

    if as_json:
        print(json.dumps({
            "ok": True,
            "tier": tier,
            "is_local_online": tier == "local-self-hosted",
            "render_quota_exhausted": tier == "github-ubuntu-emergency",
        }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
