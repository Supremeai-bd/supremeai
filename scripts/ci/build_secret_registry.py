#!/usr/bin/env python3
"""DEPRECATED shim — ইঞ্জিন এখন scripts/ci/secret_tools/registry.py-তে (Issue #1092 ফেজ ১)।

বাংলা মন্তব্য: CLI চুক্তি অক্ষত — run_all_guards.py রোস্টার ও pytest harness
পুরনো পাথেই চলবে; ফাইল-ডিলিট landing-lane admin-এর।
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    import _repo_bootstrap  # noqa: F401  — repo-root import path SSOT (direct-run lane)
except ModuleNotFoundError:  # package-import lane
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _repo_bootstrap  # noqa: F401

from scripts.ci.secret_tools.registry import (  # noqa: E402,F401 — re-export contract (#1092)
    AUDIT,
    CANON,
    OUT,
    RECONCILE,
    build_registry,
    is_fake,
    load_canonical_aliases,
    main,
    parse_audit,
)

if __name__ == "__main__":
    sys.exit(main())
