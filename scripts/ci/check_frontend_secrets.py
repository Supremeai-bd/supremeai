#!/usr/bin/env python3
"""check_frontend_secrets.py — DEPRECATED শিম (#1092 ফেজ ২)।

বাংলা মন্তব্য: আসল লজিক scripts/ci/secret_tools/guard.py-তে স্থানান্তরিত (run_frontend_secrets_check;
একটা real bug-ও সেখানে ফিক্স হয়েছে: `frontend/` ডিরেক্টরি এই রিপোতে আর নেই, আগে সেটা
silently "PASS" দেখাত)। bridge লেন ফাইল ডিলিট সমর্থন করে না (Issue #1340), তাই "সরানো"র
সমতুল্য হলো এই শিম-রূপ।
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    import _repo_bootstrap  # noqa: F401  — repo-root import path SSOT (direct-run lane)
except ModuleNotFoundError:  # package-import lane: scripts/ci এখনো sys.path-এ নেই
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _repo_bootstrap  # noqa: F401

from scripts.ci.secret_tools.guard import run_frontend_secrets_check  # noqa: E402

if __name__ == "__main__":
    sys.exit(run_frontend_secrets_check())
