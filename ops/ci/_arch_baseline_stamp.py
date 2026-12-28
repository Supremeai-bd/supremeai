"""Helper for architecture_gap_guardian baseline freshness stamping (#2950)."""
from __future__ import annotations

import json
import subprocess  # nosec B404 - static argv only
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


def current_git_sha(root: Path) -> str:
    try:
        out = subprocess.run(  # nosec B603 B607 - static argv
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, timeout=30, check=False
        )
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def stamp_baseline(path: Path, measured_sha: str, now: Optional[str] = None) -> dict:
    """বাংলা: frozen baseline-এ ``generatedAt`` ও ``measured_at_sha`` লেখে।

    শুধু মানুষের নেতৃত্বে baseline refresh-এর পরে ডাকা হয় (``--stamp-baseline``),
    প্রতিটা ``--write``-এ নয় — নইলে frozen ফাইল প্রতিবার বদলে churn তৈরি হতো।
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    data["generatedAt"] = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["measured_at_sha"] = measured_sha
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return data


def baseline_freshness_note(baseline: Optional[dict], now: Optional[str] = None) -> str:
    """বাংলা: ``--check``-এর তথ্য-বার্তা। ``generatedAt`` না থাকলে স্পষ্ট warning।"""
    stamp = (baseline or {}).get("generatedAt")
    if not stamp:
        return "WARNING: baseline-এ generatedAt নেই — `--stamp-baseline` দিয়ে refresh-এর সময় লিখুন"
    try:
        then = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return f"WARNING: baseline-এর generatedAt পড়া যায়নি: {stamp!r}"
    current = (
        datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if now
        else datetime.now(timezone.utc)
    )
    age_days = (current - then).days
    sha = (baseline or {}).get("measured_at_sha", "unknown")
    return f"baseline generatedAt {stamp} ({age_days} দিন আগে; sha {sha})"


def run_stamp_baseline(baseline_path: Path, root: Path, has_blocking: bool) -> int:
    if has_blocking:
        print("REFUSED: গেট লাল — baseline stamp করা যাবে না। আগে `--check` পাস করুন।")
        return 1
    sha = current_git_sha(root)
    stamp_baseline(baseline_path, sha)
    print(f"stamped {baseline_path.relative_to(root)} (sha {sha})")
    return 0
