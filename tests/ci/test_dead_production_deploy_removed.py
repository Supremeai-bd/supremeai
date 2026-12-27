"""#2708 Finding 10 — মৃত production_deploy মডিউল পুনরুত্থিত হওয়া আটকানোর র্যাচেট গার্ড।

`apps/core/deployment/production_deploy.py` (৭২৫ লাইন) আসল deploy/rollback
Render CD-র `.github/workflows/_cd-deploy.yml` দিয়ে হয়; এই মডিউলের প্রতিটি
deploy/rollback অপারেশন ইচ্ছাকৃতভাবে fail-loud `NotImplementedError` — ভবিষ্যতে
কেউ এই পথ ধরলে ৫০০ error পাবে। তাই মডিউলটি মুছে ফেলা হয়েছে (#2708 Finding 10)।

এই গার্ড তিনটি পুনরুত্থান-পথ বন্ধ রাখে:

  1. ফাইল-পুনরুত্থান — পুরোনো কমিট থেকে ফাইল ফিরিয়ে আনা
  2. স্ট্যাটিক রেফারেন্স — import/পাথ-স্ট্রিং দিয়ে মডিউল জীবিত রাখা
     (অনুমোদিত ব্যতিক্রম: `ops/ops/silent_errors_baseline.json` — Finding 3
     লেনে prune হবে; `docs/generated/` — রিজেন-প্রতীক্ষীণ advisory আর্টিফ্যাক্ট)
  3. ডায়নামিক ইমপোর্ট — importlib দিয়েও মডিউল লোড হওয়া যায় না

মডিউলটি আসলেই দরকার হলে এটা ফাইল ফিরিয়ে আনা ফিক্স নয় — আসল deployment
backend (Render/K8s) ওয়্যার করার নতুন লেন খুলতে হবে এবং তখন এই গার্ড সচেতনভাবে
আপডেট করতে হবে (fail-loud পুরোনো সিমুলেটর কখনোই ফিরবে না)।
"""
from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DEAD_RELPATH = "apps/core/deployment/production_deploy.py"
DEAD = REPO / DEAD_RELPATH
REF_PATTERNS = (
    "core.deployment.production_deploy",
    "core/deployment/production_deploy.py",
)
# Finding-3 লেন মুছে-যাওয়া ফাইলের baseline রো prune করবে; docs/generated
# ম্যাপগুলো রিজেন-প্রতীক্ষীণ (stale warning advisory) — দুটিই এখানে অনুমোদিত।
ALLOWED_PREFIXES = (
    "ops/ops/silent_errors_baseline.json",
    "docs/generated/",
)
SCAN_ROOTS = ("apps", "ops", "tests", "infra", "scripts", "config", "docs", ".github")
SCAN_EXTENSIONS = {
    ".py", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".md",
    ".txt", ".sh", ".args", ".cfg",
}


@pytest.mark.tier1
def test_production_deploy_file_is_not_resurrected():
    assert not DEAD.exists(), (
        f"{DEAD_RELPATH} আবার ফিরে এসেছে — এই মডিউলের প্রতিটি অপারেশন "
        "NotImplementedError (Finding 10); আসল deploy Render CD (_cd-deploy.yml) "
        "দিয়ে হয়। নতুন deployment backend দরকার হলে নতুন লেন খুলুন, মৃত সিমুলেটর "
        "পুনরুজ্জীবিত করুন না।"
    )


def _offending_references() -> list[str]:
    offenders: set[str] = set()
    excluded = {"__pycache__", ".git", "node_modules", ".venv", "venv"}
    for root_name in SCAN_ROOTS:
        base = REPO / root_name
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix not in SCAN_EXTENSIONS:
                continue
            rel = path.relative_to(REPO).as_posix()
            if rel == "tests/ci/test_dead_production_deploy_removed.py":
                continue  # গার্ড নিজেই প্যাটার্ন বহন করে
            if any(rel.startswith(prefix) for prefix in ALLOWED_PREFIXES):
                continue
            if set(path.parts) & excluded:
                continue
            if path.suffix == ".py":
                try:
                    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if (
                        isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and any(pattern in node.value for pattern in REF_PATTERNS)
                    ):
                        offenders.add(rel)
            else:
                text = path.read_text(encoding="utf-8", errors="ignore")
                if any(pattern in text for pattern in REF_PATTERNS):
                    offenders.add(rel)
    return sorted(offenders)


@pytest.mark.tier1
def test_no_live_source_references_production_deploy():
    offenders = _offending_references()
    assert not offenders, (
        "production_deploy রেফারেন্স ফিরে এসেছে (মৃত মডিউল জীবিত রাখার চেষ্টা): "
        + ", ".join(offenders)
    )


@pytest.mark.tier1
def test_dynamic_import_of_dead_module_fails():
    """importlib দিয়েও মডিউল লোড হওয়া চলবে না — যে কোনো ImportError-ই গ্রহণযোগ্য।"""
    for name in (
        "core.deployment.production_deploy",
        "apps.core.deployment.production_deploy",
    ):
        sys.modules.pop(name, None)
        try:
            importlib.import_module(name)
        except ImportError:
            continue  # প্রত্যাশিত — মডিউল নেই
        raise AssertionError(
            f"{name} importlib দিয়ে লোড হয়ে গেছে — মৃত মডিউল পুনরুত্থিত হয়েছে"
        )
