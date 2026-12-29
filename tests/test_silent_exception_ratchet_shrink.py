"""tests/test_silent_exception_ratchet_shrink.py — shrink contract (#1486).

silent_exception_ratchet কেবল নামানো যায়, বাড়ানো নয়। এই টেস্ট পিন করে:
  1. baseline ceiling = 7 (gateway_client এন্ট্রি বাদ — ফিক্সড; sample_buggy documented
     teaching fixture হিসেবে জীবিত); ইতিহাস: 9→8 (#1486) → 7 (2026-12-13-এর আগে আরও
     একটি silent site সত্যিই ফিক্স হয়েছিল — ratchet --check PASS ceiling 7);
  2. examples/gateway_client.py নিজেই শূন্য silent site — উদাহরণ ভালো practice শেখাবে;
  3. ratchet --check ও silent_failure_guard --check উভয়ই PASS।
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RATCHET = REPO_ROOT / "ops/ci/silent_exception_ratchet.py"
BASELINE = REPO_ROOT / "ops/ci/silent_exception_ratchet_baseline.json"
GATEWAY_EXAMPLE = REPO_ROOT / "public-mirror/examples/gateway_client.py"


def _load_ratchet():
    spec = importlib.util.spec_from_file_location("ser_shrink", RATCHET)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_baseline_ceiling_is_7_without_gateway_entry():
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    # বাংলা: ceiling কেবল নামতে পারে — 9→8 (#1486) → 7 (silent_exception_ratchet.py --check
    # PASS এবং baseline ফাইল total=7); টেস্ট-পিন পুরোনো 8-এ আটকে থাকায় nightly লাল হচ্ছিল (#2265)।
    assert data["total"] == 7, f"ceiling কেবল নামতে পারে (9→8→7); এখন {data['total']}"
    assert "examples/gateway_client.py" not in data["sites"], (
        "gateway_client ফিক্সড — এন্ট্রি ফিরে এলে silent example পুনরায় চালু হলো"
    )
    assert data["sites"].get("apps/core/examples/sample_buggy.py") == 1, (
        "sample_buggy documented teaching fixture — এন্ট্রি রাখা চুক্তি; এটি না মিললে "
        "ফাইলটি বদলেছে: baseline হালনাগাদ করো অথবা fixture পুনঃস্থাপন করো"
    )


def test_gateway_example_has_zero_silent_sites():
    m = _load_ratchet()
    src = GATEWAY_EXAMPLE.read_text(encoding="utf-8")
    assert m.count_silent_sites(src) == 0, (
        "উদাহরণ মডিউল আবার silent handler শিখালে নয় — diagnostic-carrying fallback ব্যবহার করো"
    )


def test_ratchet_and_guard_checks_pass():
    for script in (RATCHET, REPO_ROOT / "ops/ci/silent_failure_guard.py"):
        r = subprocess.run(
            [sys.executable, str(script), "--check"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=180, check=False,
        )
        assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
