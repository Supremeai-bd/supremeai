#!/usr/bin/env python3
"""Persist warnings/hints so the nightly consolidated report never drops them.

Why this exists
---------------
GitHub's annotation aggregation is **lossy for non-failing lines**: advisory
``::warning::`` / ``::notice::`` output can stream live but is not always
persisted into the final job-annotation view (see nightly run 50592452050, where
6 advisory hints were visible live yet absent from the stored summary). The
nightly's aggregated report (``generate_audit_summary.py``) only reads
``ci-reports/{errors,warnings,hints}.txt`` — and today **nothing writes those
files**. So advisory findings disappear from both the GitHub summary *and* the
consolidated report.

This helper makes a guard's finding BOTH visible now (``::warning::`` /
``::notice::``) AND durable (appended to the right ``ci-reports`` file) so the
pipeline summary always shows errors, warnings **and** hints in an organized way.

Usage (from a guard script)::

    from scripts.ci.emit_finding import emit_warning, emit_hint

    emit_warning("Redis quota monitor could not complete (exit 3)")
    emit_hint("cloudflare:primary at 80% (4/5 cron triggers used)")

Both are no-ops-safe: missing ``ci-reports`` dir is created, and a missing
``GITHUB_STEP_SUMMARY`` only skips the live print.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Ordered, validated destinations. Advisory levels + unassessed/partial marker (#2443):
# errors should fail the job directly rather than be "emitted" here.
_LEVEL_FILES = {
    "warning": "warnings.txt",
    "hint": "hints.txt",
    "not_assessed": "not_assessed.txt",
}
_GH_LEVEL = {"warning": "warning", "hint": "notice", "not_assessed": "warning"}


def emit(level: str, message: str) -> None:
    """Emit ``message`` at ``level`` ('warning' or 'hint').

    Appends to ``ci-reports/{warnings,hints}.txt`` (creating the dir) and prints a
    GitHub ``::warning::`` / ``::notice::`` command so it is visible in the live
    log and the run summary.
    """
    if level not in _LEVEL_FILES:
        raise ValueError(f"emit(): level must be one of {sorted(_LEVEL_FILES)} (got {level!r})")
    message = " ".join(str(message).split()).strip()
    if not message:
        raise ValueError("emit(): empty message")

    report_dir = Path(os.environ.get("CI_REPORT_DIR", "ci-reports"))
    try:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / _LEVEL_FILES[level]).open("a", encoding="utf-8").write(message + "\n")
    except OSError:
        # Never let report persistence break a guard; the live print still fires.
        pass

    # Live, pipeline-friendly output. "\r" would corrupt the command; strip it.
    safe = message.replace("\r", " ").replace("\n", " ")
    print(f"::{_GH_LEVEL[level]}::{safe}")


def emit_warning(message: str) -> None:
    emit("warning", message)


def emit_hint(message: str) -> None:
    emit("hint", message)


if __name__ == "__main__":
    # CLI: `python emit_finding.py warning "text"`  /  `... hint "text"`
    if len(sys.argv) < 3 or sys.argv[1] not in _LEVEL_FILES:
        print("usage: emit_finding.py <warning|hint> <message>", file=sys.stderr)
        raise SystemExit(2)
    emit(sys.argv[1], " ".join(sys.argv[2:]))
