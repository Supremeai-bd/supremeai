#!/usr/bin/env python3
"""Shared provenance stamp for dead-code/shim inventory tools (#2120).

একই provenance লজিক দুই inventory স্ক্রিপ্টে ডুপ্লিকেট না রেখে এখানে রাখা হলো
(anti-duplication guard); দুই স্ক্রিপ্টই এখান থেকে নেয়।
"""

from __future__ import annotations

import subprocess  # nosec B404 - list-argv git reads for provenance stamp only
from datetime import datetime, timezone
from pathlib import Path


def collect_provenance(root: Path | str) -> dict:
    """Best-effort SHA + execution-time freshness stamp. Never crashes caller."""
    prov: dict = {
        "head_sha": None,
        "head_ref": None,
        "executed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tree_dirty": None,
    }
    cwd = str(root)
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True, text=True, check=False, cwd=cwd, timeout=10,
        )  # nosec B603,B404
        if head.returncode == 0:
            prov["head_sha"] = head.stdout.strip() or None
        ref = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, check=False, cwd=cwd, timeout=10,
        )  # nosec B603,B404
        if ref.returncode == 0:
            prov["head_ref"] = ref.stdout.strip() or None
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True, text=True, check=False, cwd=cwd, timeout=10,
        )  # nosec B603,B404
        if dirty.returncode == 0:
            prov["tree_dirty"] = bool(dirty.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass  # provenance হলো best-effort মেটাডেটা — measurement নিজে ব্যর্থ হবে না
    return prov
