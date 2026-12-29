#!/usr/bin/env python3
"""Coverage quality gate — evaluates coverage.json against tiered policy.

INTEGRITY FIX (final-test hardening-2, 2026-09-14):
The previous matcher compared policy globs like ``backend/core/llm/**``
against paths as they appear in coverage.json (``core/llm/...`` — relative
to the backend root, because pytest runs with ``--cov=core --cov=api ...``
inside ./backend). No path ever matched, both tiers accumulated ZERO files,
and the divide-by-zero guard reported a vacuous 100.00% "pass". The gate has
never enforced anything.

This version:
1. Normalises paths — every file is matched both bare and with the
   ``backend/`` prefix, and ``dir/**`` patterns match any depth below ``dir``.
2. Fails closed — a tier that matches ZERO files is a policy/coverage-scope
   drift (or a broken combine), not a perfect score.
3. Emits evidence — matched file/statement counts per tier plus the worst
   offenders (most missed lines), so CI logs show real numbers.

Caller (2026-12-07, dead-code audit WIRE): the nightly ``full-suite-ratchet``
job in ``.github/workflows/ops-maintenance.yml`` runs every suite with
``--cov=core --cov-config=core/.coveragerc`` from the repo root, then
``coverage json`` and this gate. coverage.json keys are therefore repo-root
relative (``core/llm/x.py``) and so are the policy globs; the ``backend/``
spelling below is kept only for old artifacts. Wiring is pinned by
``tests/ci/test_coverage_gate_wiring.py``.

PR-LANE FLOOR (audit 2026-12-09, P1-6): the ``pr:`` numbers were measured on the
nightly full-suite union (~86k tests). The PR lane runs only
``config/ci/pr-battery.args`` (~80 files, path-sharded: core/gateway/browser/
tests/infra), which measures core at critical 33.38% / important 24.87% /
overall 32.46% — the nightly floor is unreachable there, so the PR lane could
never have gated anything. ``--profile pr-lane`` therefore reads ``pr_lane:``
floors from the policy (measured-minus-headroom). Nightly keeps the high
``pr:`` floor via ``--profile nightly`` (the default).

GATEWAY/BROWSER TIERS (issue #2708 finding #2): the PR battery now runs with
``--cov=apps/core --cov=apps/gateway --cov=apps/browser`` and the PR-lane
gate evaluates ``gateway`` and ``browser`` tiers alongside the core ones, so
their production files get their own floors instead of being invisible to the
gate. Tiers are resolved from the policy by name — each tier name in
``--tiers`` must exist as a top-level glob list in coverage_policy.yaml — so
adding a tier is a policy change, not a code change.
"""

import argparse
import fnmatch
import json
import sys

import yaml
from loguru import logger

BACKEND_PREFIX = "backend/"


def _path_forms(file_path: str) -> list[str]:
    """Return the candidate spellings of a coverage.json path.

    coverage.json paths are relative to the backend root (e.g. ``core/llm/x.py``);
    policy globs may be written either bare or with a ``backend/`` prefix. Both
    spellings are tried so the gate is insensitive to the authoring choice.
    """
    forms = [file_path]
    # PR coverage scopes the migrated package by its physical repo path
    # (apps/core), while nightly still invokes --cov=core. Treat these as
    # equivalent policy spellings so both lanes evaluate the same tiers.
    if file_path.startswith("apps/core/"):
        forms.append(file_path[len("apps/") :])
    elif file_path.startswith("core/"):
        forms.append("apps/" + file_path)
    if file_path.startswith(BACKEND_PREFIX):
        forms.append(file_path[len(BACKEND_PREFIX) :])
    else:
        forms.append(BACKEND_PREFIX + file_path)
    return forms


def matches_pattern(file_path: str, patterns: list) -> bool:
    """Check if file_path matches any policy glob.

    Supported pattern shapes:
    - ``dir/**``   → anything at or below ``dir`` (any depth)
    - ``dir/*``    → direct children of ``dir`` (fnmatch)
    - ``prefix*``  → fnmatch glob (e.g. ``services/memory*``)
    - exact path   → equality
    Both bare and ``backend/``-prefixed spellings of file_path are tried.
    """
    for base in _path_forms(file_path):
        for p in patterns:
            if p.endswith("/**"):
                d = p[:-3]
                if base == d or base.startswith(d + "/"):
                    return True
            elif fnmatch.fnmatch(base, p) or p in base:
                return True
    return False


def _tier_stats(files: dict, patterns: list) -> dict:
    """Aggregate statements/coverage for a tier and list matched files."""
    stmts = covered = 0
    matched = []
    for file_path, info in files.items():
        summary = info.get("summary", {})
        s = summary.get("num_statements", 0)
        c = summary.get("covered_lines", 0)
        if matches_pattern(file_path, patterns):
            stmts += s
            covered += c
            matched.append((file_path, s, c))
    return {"stmts": stmts, "covered": covered, "matched": matched}


def _evaluate_tier(name: str, stats: dict, threshold: float, failed: bool) -> bool:
    """Log evidence for one tier and return the updated failed flag."""
    matched = stats["matched"]
    if not matched:
        # Fail closed: zero files matched means the policy globs no longer
        # align with the coverage scope, or the combine produced garbage.
        logger.error(
            f"❌ {name} tier matched 0 files in coverage.json — policy/coverage "
            "scope drift (globs never match = vacuous pass is forbidden). "
            "Fix coverage_policy.yaml paths or the pytest --cov scope."
        )
        return True

    if stats["stmts"] == 0:
        logger.error(f"❌ {name} tier matched {len(matched)} files but 0 statements.")
        return True

    pct = stats["covered"] / stats["stmts"] * 100
    status_icon = "✅" if pct >= threshold else "❌"
    logger.info(
        f"{status_icon} {name} Modules Coverage: {pct:.2f}% "
        f"(Threshold: {threshold}%) — {len(matched)} files, "
        f"{stats['covered']}/{stats['stmts']} statements"
    )

    # Evidence: the 5 files with the most missed lines, so every CI run
    # shows where the next tests should go.
    worst = sorted(matched, key=lambda t: t[1] - t[2], reverse=True)[:5]
    for fp, s, c in worst:
        missed = s - c
        if missed > 0:
            logger.info(f"   · {fp}: {c}/{s} covered ({missed} missed)")

    if pct < threshold:
        logger.error(
            f"❌ {name} coverage {pct:.2f}% is below {threshold}% — "
            "add tests for the worst offenders listed above."
        )
        return True
    return failed


def main():
    parser = argparse.ArgumentParser(
        description="Evaluate coverage against policy thresholds."
    )
    parser.add_argument("cov_file", help="Path to coverage.json")
    parser.add_argument("policy_file", help="Path to coverage_policy.yaml")
    parser.add_argument(
        "--tiers",
        default="overall,critical,important",
        help="Comma-separated list of tiers to evaluate (e.g., 'critical,important')",
    )
    parser.add_argument(
        "--profile",
        choices=("nightly", "pr-lane"),
        default="nightly",
        help=(
            "nightly = full-suite union floors (thresholds.*.pr); "
            "pr-lane = the same gate over config/ci/pr-battery.args, using policy pr_lane.*.floor"
        ),
    )
    parser.add_argument("--json", action="store_true",
                        help="stdout-এ JSON (agent contract); human log stderr-এই থাকে")
    args = parser.parse_args()

    def _emit_json(payload: dict) -> None:
        """--json সক্রিয় থাকলে stdout-এ payload (একবারই)।"""
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))

    active_tiers = [t.strip().lower() for t in args.tiers.split(",") if t.strip()]

    try:
        with open(args.policy_file) as f:
            policy = yaml.safe_load(f)
    except Exception as e:
        logger.error(f"Failed to load policy.yaml: {e}")
        _emit_json({"ok": False, "reason": "failed to load policy file", "error": str(e)})
        sys.exit(1)

    try:
        with open(args.cov_file) as f:
            coverage_data = json.load(f)
    except Exception as e:
        logger.error(f"Failed to load coverage JSON: {e}")
        _emit_json({"ok": False, "reason": "failed to load coverage JSON", "error": str(e)})
        sys.exit(1)

    thresholds = policy.get("thresholds", {})
    pr_lane = policy.get("pr_lane", {})

    def _floor(tier: str, fallback: float) -> float:
        """নির্বাচিত প্রোফাইলের ফ্লোর — PR-লেন কখনো nightly-ফ্লোরে যায় না।"""
        if args.profile == "pr-lane":
            value = (pr_lane.get(tier) or {}).get("floor")
            if value is None:
                logger.error(
                    f"❌ pr_lane.{tier}.floor missing from policy — refusing to fall back "
                    "to the nightly threshold (it is unreachable on the PR battery)."
                )
                _emit_json({"ok": False, "reason": f"pr_lane.{tier}.floor missing", "tier": tier})
                sys.exit(2)
            return float(value)
        return float(fallback)

    files = coverage_data.get("files", {})
    if not files:
        logger.error(
            "❌ coverage.json contains no file entries — combine failed or wrong file."
        )
        _emit_json({"ok": False, "reason": "coverage.json contains no file entries"})
        sys.exit(1)

    overall_coverage = coverage_data.get("totals", {}).get("percent_covered", 0.0)

    failed = False
    results: list[dict] = []

    logger.info("=========================================")
    logger.info("   SUPREMEAI MULTI-LAYER COVERAGE GATE   ")
    logger.info(f"   Active Tiers: {', '.join(active_tiers)}")
    logger.info(f"   Profile: {args.profile}")
    logger.info("=========================================")

    # 1. Overall
    if "overall" in active_tiers:
        overall_pr_thresh = _floor(
            "overall", thresholds.get("overall", {}).get("pr", 30)
        )
        logger.info(
            f"Overall Coverage: {overall_coverage:.2f}% (Threshold: {overall_pr_thresh}%)"
        )
        if overall_coverage < overall_pr_thresh:
            logger.error(
                f"❌ Overall coverage {overall_coverage:.2f}% is below {overall_pr_thresh}%"
            )
            failed = True
        else:
            logger.info("✅ Overall coverage passed.")
        results.append({"tier": "overall", "coverage_pct": overall_coverage,
                        "threshold_pct": overall_pr_thresh,
                        "passed": overall_coverage >= overall_pr_thresh})

    # Tiers 2-N: every named tier in --tiers (critical/important/gateway/...)
    # resolves its glob list from the policy by name — adding a tier is a
    # policy change, not a code change. Overall (1) is handled above.
    for tier in active_tiers:
        if tier == "overall":
            continue
        patterns = policy.get(tier)
        if not isinstance(patterns, list) or not patterns:
            logger.error(
                f"❌ tier '{tier}' has no glob list in policy — refusing to gate on a "
                "missing tier (add it to coverage_policy.yaml)."
            )
            _emit_json({"ok": False, "reason": "tier has no glob list in policy", "tier": tier})
            sys.exit(2)
        fallback = float((thresholds.get(tier) or {}).get("pr", 0.0) or 0.0)
        tier_thresh = _floor(tier, fallback)
        stats = _tier_stats(files, patterns)
        tier_failed = _evaluate_tier(tier.capitalize(), stats, tier_thresh, False)
        failed = failed or tier_failed
        _stmts = stats["stmts"]
        results.append({"tier": tier,
                        "coverage_pct": round(stats["covered"] / _stmts * 100, 2) if _stmts else 0.0,
                        "threshold_pct": tier_thresh, "passed": not tier_failed,
                        "files_matched": len(stats["matched"]),
                        "statements": _stmts, "covered_lines": stats["covered"]})

    logger.info("=========================================")

    _emit_json({"ok": not failed, "profile": args.profile,
                "overall_coverage_pct": overall_coverage, "tiers": results})

    if failed:
        logger.error("Quality Gate FAILED. Please add tests for your changes.")
        sys.exit(1)
    else:
        logger.info("Quality Gate PASSED. Great job!")
        sys.exit(0)


if __name__ == "__main__":
    main()
