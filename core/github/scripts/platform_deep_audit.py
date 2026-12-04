#!/usr/bin/env python3
"""platform deep-audit — deprecated thin-import shim (#1560)।

বাংলা মন্তব্য: এই পাথের পুরনো কপিটি `.github/scripts/platform_deep_audit.py` থেকে
~৩২৭ লাইনে বিচ্যুত হয়ে গিয়েছিল এবং #1559-এর পর হার্ডকোডেড keep-warm primary URL
রিপোর্ট করছিল — Rule-12 Hard Cut + Rule-13 benefit-check অনুযায়ী ডুপ্লিকেট
ইমপ্লিমেন্টেশন বাদ দিয়ে একমাত্র ক্যানোনিক্যাল ইমপ্লিমেন্টেশনে delegate করা হলো:
`.github/scripts/platform_deep_audit.py` (vault-driven dynamic discovery)।

সরাসরি ডিলিট না করে thin-import shim রাখার কারণ:
- পুরনো exec/import-পাথ ভাঙে না (যেমন tests/ci/test_render_mcp_account_binding.py
  এই পাথ স্ক্যান করে);
- জেনারেটেড বেসলাইন/ইনভেন্টরি সেনসাস (bandit_sast_baseline.json,
  provider_key_inventory.json, env_registry.json, silent_errors_baseline.json)
  পাথ-স্থিতিশীল থাকে — stale-path ঝুঁকি শূন্য।

নতুন কোনো ফিচার/ফিক্স এখানে যোগ করবেন না — একমাত্র ক্যানোনিক্যাল ফাইলে করুন।
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys

# বাংলা মন্তব্য: পাথ-গণিত — এই ফাইল core/github/scripts/ এ, রিপো-রুট = parents[3]।
_CANONICAL = (
    pathlib.Path(__file__).resolve().parents[3]
    / ".github"
    / "scripts"
    / "platform_deep_audit.py"
)

_spec = importlib.util.spec_from_file_location("platform_deep_audit_canonical", _CANONICAL)
if _spec is None or _spec.loader is None:  # pragma: no cover — ক্যানোনিক্যাল ফাইল অনুপস্থিত
    raise ImportError(f"canonical platform_deep_audit missing: {_CANONICAL}")
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

# বাংলা মন্তব্য: ক্যানোনিক্যাল এন্ট্রি-পয়েন্ট re-export — import করলে পুরনো API অক্ষত থাকে।
main = _mod.main

if __name__ == "__main__":
    sys.exit(main())
