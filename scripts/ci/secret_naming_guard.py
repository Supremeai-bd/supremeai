#!/usr/bin/env python3
"""DEPRECATED shim — ইঞ্জিন এখন scripts/ci/secret_tools/guard.py-তে (Issue #1092 ফেজ ১)।

বাংলা মন্তব্য: CLI চুক্তি অক্ষত — ops-maintenance.yml-এর `--check`, pytest
harness-এর `--self-test` ও রোস্টার কল-সাইট পুরনো পাথেই চলবে; ফাইল-ডিলিট
landing-lane admin-এর (ব্রিজে deletion মোড নেই)।
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    import _repo_bootstrap  # noqa: F401  — repo-root import path SSOT (direct-run lane)
except ModuleNotFoundError:  # package-import lane: scripts/ci এখনো sys.path-এ নেই
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _repo_bootstrap  # noqa: F401

from scripts.ci.secret_tools.guard import (  # noqa: E402,F401 — re-export contract (#1092)
    REGISTRY,
    build_alias_map,
    load_registry,
    main,
    scan,
    self_test,
)

if __name__ == "__main__":
    sys.exit(main())
