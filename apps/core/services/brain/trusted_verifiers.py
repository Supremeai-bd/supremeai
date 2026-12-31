"""Single shared source of truth for the Brain trusted-verifier allowlist.

বাংলা: বিশ্বস্ত verifier শনাক্তকারীদের একক শেয়ার্ড তালিকা (Rule 16 — single
shared capability, full-surface wiring)। Checked-in baseline (মডিউলের পাশে —
brain Docker context-এর ভেতরে, তাই ইমেজে সবসময় উপলব্ধ) ও runtime env
(`BRAIN_TRUSTED_VERIFIERS`) একসাথে মিলে চূড়ান্ত allowlist দেয়। অজানা
verifier কল-সাইটে fail-closed থাকে — baseline বা env-এ না থাকলে বিশ্বাস পায় না।
"""

from __future__ import annotations

import json
import os
from pathlib import Path

TRUSTED_VERIFIERS_ENV = "BRAIN_TRUSTED_VERIFIERS"

# Checked-in baseline sits next to this module so the isolated brain Docker
# image (docker_context: apps/core/services/brain) always ships it. A missing
# or malformed baseline degrades to env-only — never raises, never widens trust.
BASELINE_PATH = Path(__file__).resolve().with_name("trusted_verifiers_baseline.json")


def trusted_verifier_allowlist() -> frozenset[str]:
    """Return the merged trusted-verifier allowlist (baseline ∪ env).

    - Baseline: ``trusted_verifiers_baseline.json`` next to this module.
    - Env: ``BRAIN_TRUSTED_VERIFIERS`` comma-separated verifier IDs.
    - Call sites still reject any verifier outside this set (fail-closed).
    """
    verifiers: set[str] = set()
    try:
        data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        baseline = data.get("verifiers", []) if isinstance(data, dict) else []
        for item in baseline:
            if isinstance(item, str) and item.strip():
                verifiers.add(item.strip())
    except (OSError, ValueError):
        pass
    verifiers |= {
        item.strip()
        for item in os.getenv(TRUSTED_VERIFIERS_ENV, "").split(",")
        if item.strip()
    }
    return frozenset(verifiers)
