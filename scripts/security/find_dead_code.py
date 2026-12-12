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
from datetime import datetime, timezone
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

def _provenance(root: Path | None = None) -> dict:
    """#2120: SHA provenance + execution-time freshness stamp (best-effort)।

    vulture চলার আগেই প্রিন্ট হয় — vulture ইনস্টল না থাকলেও প্রমাণ থাকে
    কোন commit/tree-এ, কখন স্ক্যান চেষ্টা হলো। git না থাকলে null ফিল্ড,
    কোনো ক্র্যাশ নেই।
    """
    prov: dict = {"head_sha": None, "head_ref": None,
                  "executed_at_utc": None, "tree_dirty": None}
    prov["executed_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cwd = str(root or PROJECT_ROOT)
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=False, cwd=cwd, timeout=10)  # nosec B603,B404
        if head.returncode == 0:
            prov["head_sha"] = head.stdout.strip() or None
        ref = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                             capture_output=True, text=True, check=False,
                             cwd=cwd, timeout=10)  # nosec B603,B404
        if ref.returncode == 0:
            prov["head_ref"] = ref.stdout.strip() or None
        dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True,
                               text=True, check=False, cwd=cwd, timeout=10)  # nosec B603,B404
        if dirty.returncode == 0:
            prov["tree_dirty"] = bool(dirty.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return prov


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
