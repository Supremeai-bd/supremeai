#!/usr/bin/env python
"""
check_dependencies.py
=====================
SupremeAI 2.0 প্রজেক্টের জন্য একটি স্বয়ংক্রিয় Dependency Health Checker।

এই স্ক্রিপ্টটি Node.js (pnpm) এবং Python (Poetry) উভয় ইকোসিস্টেমের
নির্ভরতা বা dependency স্ক্যান করে এবং পরিচিত নিরাপত্তা ঝুঁকি (vulnerabilities)
এবং অন্যান্য সমস্যা খুঁজে বের করে।

ব্যবহার:
python ops/security/check_dependencies.py
"""

import shutil
import subprocess  # nosec B404 - static audit tools with shell=False only
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent.parent

# বাংলা: workflow budget15মিনিট; প্রতিটি local check সর্বোচ্চ2মিনিট, hang নয়।
COMMAND_TIMEOUT_SECONDS = 120


def run_command(command: list[str], working_dir: Path) -> bool:
    """বাংলা: trusted argv চালায়; missing tool/process failure কখনো সফল scan নয়।"""
    if (
        not isinstance(command, list)
        or not command
        or any(not isinstance(arg, str) for arg in command)
        or not command[0].strip()
    ):
        print("❌ কমান্ডটি non-empty argv list হতে হবে; shell string নিষিদ্ধ।")
        return False
    executable = shutil.which(command[0])
    if executable is None:
        print(f"❌ প্রয়োজনীয় tool পাওয়া যায়নি: {command[0]}")
        return False
    print(f"\n📂 ডিরেক্টরি: {working_dir}")
    print(f"🚀 argv চালানো হচ্ছে: {command!r}")
    try:
        # বাংলা: executable path-এ space বা args-এ shell syntax হলেও literal থাকবে।
        process = subprocess.run(  # nosec B603 - resolved executable with shell=False
            [executable, *command[1:]],
            shell=False,
            check=True,
            capture_output=True,
            text=True,
            cwd=working_dir,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
        print(process.stdout)
        print("✅ কমান্ড সফলভাবে সম্পন্ন হয়েছে।")
        return True
    except subprocess.CalledProcessError as exc:
        print(f"❌ কমান্ড ব্যর্থ হয়েছে (exit {exc.returncode})।")
        print(exc.stdout)
        print(exc.stderr)
    except subprocess.TimeoutExpired:
        print("❌ কমান্ডের সময়সীমা শেষ; check অসম্পূর্ণ।")
    except OSError as exc:
        # cwd/tool missing etc — honest fail with the reason, never a traceback
        print(f"❌ কমান্ড চালানো যায়নি: {exc}।")
    except OSError:
        # বাংলা: PATH resolution-এর পর tool সরে যাওয়া/permission/cwd error-ও failure।
        print("❌ কমান্ড চালানো যায়নি; tool/working directory পরীক্ষা করুন।")
    return False


def main():
    """মূল ফাংশন যা প্রজেক্টের সকল dependency স্ক্যান করে।"""
    print("ጤ SupremeAI Dependency Health Checker শুরু হচ্ছে...")

    overall_success = True

    # --- Node.js / pnpm Dependency Scan ---
    print("\n" + "="*60)
    print("🟢 Node.js (pnpm) ecosystem স্ক্যান করা হচ্ছে...")
    # `pnpm audit --prod` কমান্ডটি পরিচিত দুর্বলতা খুঁজে বের করে।
    # বাংলা (#3704): --prod = ডিপ্লয়্ড attack-surface অডিট — CI-gate-এর
    # সিগনাল এটাই। dev-tree-র কিছু advisory-র কোনো patched version নেই
    # (braces/http-cache-semantics/node-forge <0.0.0) — সেগুলো আলাদা
    # ট্র্যাকিংয়ে (issue #3704), false-RED CI-signal নয়।
    studio_dir = PROJECT_ROOT / "studio"
    if studio_dir.is_dir() and (studio_dir / "package.json").exists():
        if not run_command(["pnpm", "audit", "--prod"], studio_dir):
            print("\n🚨 Node.js ইকোসিস্টেমে নিরাপত্তা ঝুঁকি পাওয়া গেছে!")
            overall_success = False
    else:
        print("\nℹ️ studio/ ডিরেক্টরি অনুপস্থিত — Node.js pnpm audit স্কিপ করা হয়েছে (retired surface)।")

    # --- Python / Poetry Dependency Scan ---
    print("\n" + "="*60)
    print("🐍 Python (Poetry) ecosystem স্ক্যান করা হচ্ছে...")
    # #2567 restructure: backend moved core/ -> apps/core/ (poetry check
    # crashed on the missing cwd → nightly Dependency Health Scan red).
    backend_dir = PROJECT_ROOT / "apps" / "core"
    # `poetry check` কমান্ডটি pyproject.toml এবং poetry.lock ফাইলের মধ্যে অসামঞ্জস্য পরীক্ষা করে।
    if not run_command(["poetry", "check"], backend_dir):
        print("\n🚨 Poetry dependency-তে অসামঞ্জস্য পাওয়া গেছে!")
        overall_success = False

    print("\n" + "="*60)
    if overall_success:
        print("✅ অভিনন্দন! চালানো dependency checks সফল; Poetry check শুধু configuration consistency, CVE scan নয়।")
    else:
        print("❌ স্ক্যান ব্যর্থ হয়েছে। উপরে উল্লিখিত সমস্যাগুলো সমাধান করুন।")
        sys.exit(1) # CI/CD পাইপলাইনে ব্যর্থতা রিপোর্ট করার জন্য

if __name__ == "__main__":
    main()
