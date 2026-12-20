#!/usr/bin/env python
"""
find_dead_code.py
=================
SupremeAI 2.0 প্রজেক্টের জন্য একটি স্বয়ংক্রিয় Dead Code Detector।

এই স্ক্রিপ্টটি `vulture` লাইব্রেরি ব্যবহার করে Python কোডবেস স্ক্যান করে এবং
অব্যবহৃত কোড (unused functions, classes, variables) খুঁজে বের করে রিপোর্ট করে।

ব্যবহার:
python scripts/quality/find_dead_code.py

পূর্বশর্ত:
এই স্ক্রিপ্টটি চালানোর আগে আপনাকে `vulture` ইনস্টল করতে হবে:
`pip install vulture`
অথবা, আপনার `pyproject.toml` ফাইলে যোগ করুন:
`vulture = "^2.3"`
"""

import json
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path

# --- কনফিগারেশন ---

# প্রজেক্টের রুট ডিরেক্টরি
PROJECT_ROOT = Path(__file__).parent.parent.parent

# যে ডিরেক্টরিগুলো স্ক্যান করা হবে
# Real Python roots (the old "backend/" layout is gone); missing dirs are skipped.
SCAN_PATHS = [
    p
    for p in (PROJECT_ROOT / name for name in ("core", "gateway", "browser", "scripts"))
    if p.is_dir()
]

# Vulture-এর জন্য সর্বনিম্ন কনফিডেন্স লেভেল (0-100)
# 80% এর মানে হলো, vulture শুধুমাত্র সেই কোড রিপোর্ট করবে যা ৮০% বা তার বেশি সম্ভাবনায় অব্যবহৃত।
MIN_CONFIDENCE = 80

# যে ফাইল বা ডিরেক্টরিগুলো স্ক্যান থেকে বাদ দেওয়া হবে
EXCLUDE_PATTERNS = [
    "*/.venv/*",
    "*/__pycache__/*",
    "*/alembic/*", # Alembic মাইগ্রেশন ফাইলগুলো সাধারণত সরাসরি কল করা হয় না
]

def _load_collect_provenance():
    """Shared provenance impl loader (#2120) — no sys.path mutation."""
    try:
        from scripts.ci.inventory_provenance import collect_provenance
        return collect_provenance
    except ModuleNotFoundError:
        import importlib.util as _ilu
        _p = Path(__file__).resolve().parents[1] / "ci" / "inventory_provenance.py"
        _s = _ilu.spec_from_file_location("inventory_provenance", _p)
        if _s is None or _s.loader is None:
            raise
        _m = _ilu.module_from_spec(_s)
        _s.loader.exec_module(_m)
        return _m.collect_provenance


collect_provenance = _load_collect_provenance()


def _provenance(root: Path | None = None) -> dict:
    """#2120: SHA provenance + execution-time freshness stamp (best-effort)।

    vulture চলার আগেই প্রিন্ট হয় — vulture ইনস্টল না থাকলেও প্রমাণ থাকে
    কোন commit/tree-এ, কখন স্ক্যান চেষ্টা হলো। git না থাকলে null ফিল্ড,
    কোনো ক্র্যাশ নেই। Shared impl: scripts/ci/inventory_provenance.py
    """
    return collect_provenance(root or PROJECT_ROOT)


def main():
    """মূল ফাংশন যা Vulture ব্যবহার করে অব্যবহৃত কোড খুঁজে বের করে।"""

    # #2120: provenance হেডার সবসময় প্রথম লাইনে — freshness প্রমাণ সহ
    print(f"PROVENANCE {json.dumps(_provenance(), ensure_ascii=False)}")
    print("🦅 SupremeAI Dead Code Detector শুরু হচ্ছে...")
    print(f"🎯 স্ক্যান করার পাথ: {[str(p.relative_to(PROJECT_ROOT)) for p in SCAN_PATHS]}")
    print(f"⚙️ সর্বনিম্ন কনফিডেন্স: {MIN_CONFIDENCE}%\n")

    try:
        command = [
            sys.executable, "-m", "vulture",
            "--min-confidence", str(MIN_CONFIDENCE),
            "--exclude", ",".join(EXCLUDE_PATTERNS),
        ] + [str(p) for p in SCAN_PATHS]

        result = subprocess.run(command, capture_output=True, text=True, check=False)  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation

        if result.returncode == 0:
            print("✅ অভিনন্দন! কোনো অব্যবহৃত কোড পাওয়া যায়নি।")
        else:
            print("🚨 সম্ভাব্য অব্যবহৃত কোড পাওয়া গেছে:")
            print("-" * 70)
            print(result.stdout.strip())
            print("-" * 70)
            print("\n💡 পরামর্শ: যদি এগুলো ফলস পজিটিভ হয়, তাহলে সেগুলোকে একটি `.vulture-whitelist.py` ফাইলে যোগ করুন।")
            # CI/CD পাইপলাইনে ব্যর্থতা রিপোর্ট করার জন্য
            # exit(1) # আপাতত কমেন্ট করে রাখা হলো, যাতে বিল্ড ব্লক না হয়।

    except FileNotFoundError:
        print("❌ ত্রুটি: `vulture` ইনস্টল করা নেই।")
        print("   দয়া করে `pip install vulture` কমান্ডটি চালান।")
        sys.exit(1)
    except Exception as e:
        print(f"❌ একটি অপ্রত্যাশিত ত্রুটি ঘটেছে: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
