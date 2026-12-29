"""#2708 Finding 10 — মৃত production_deploy সিমুলেটরের টুম্বস্টোন গার্ড।

`apps/core/deployment/production_deploy.py` (৭২৫ লাইন) আসল deploy/rollback
Render CD-র `.github/workflows/_cd-deploy.yml` দিয়ে হয়; সিমুলেটরের প্রতিটি
deploy/rollback অপারেশন ইচ্ছাকৃতভাবে fail-loud — ভবিষ্যতে কেউ এই পথ ধরলে
৫০০ error পাবে। সিমুলেটর কোড ১০০% সরানো হয়েছে (#2708 Finding 10); মূল
পরিকল্পনা ছিল ফাইলসহ মুছে ফেলা, কিন্তু autonomous রাইট-পাথে connector-এর
delete অপারেশন approval-gate-এ আটকায় (Tower-এ ফাইল-ডিলিট টুল নেই) — তাই
পাথটি এখন ন্যূনতম টুম্বস্টোন। HITL-অনুমোদন পাওয়া মাত্র টুম্বস্টোনটিও মুছে
ফেলা যাবে এবং এই গার্ড আবার file-absence র্যাচেটে ফিরে যাবে।

গার্ড তিনটি পুনরুত্থান-পথ বন্ধ রাখে:

  1. সিমুলেটর-সারফেস পুনরুত্থান — টুম্বস্টোনে class/async/deployment-import
     ফিরলে fail
  2. স্ট্যাটিক রেফারেন্স — import/পাথ-স্ট্রিং দিয়ে সিমুলেটর জীবিত রাখা
     (অনুমোদিত ব্যতিক্রম: `ops/ops/silent_errors_baseline.json` — Finding 3
     লেনে prune হবে; `docs/generated/` — রিজেন-প্রতীক্ষীণ advisory আর্টিফ্যাক্ট)
  3. ডায়নামিক লোড — importlib-এ লোড হলেও রিটায়ার্ড সিম্বল expose করা চলবে না

আসলেই deployment backend দরকার হলে এটা এই পাথ ফিরিয়ে আনার ফিক্স নয় — আসল
backend (Render/K8s) ওয়্যার করার নতুন লেন খুলতে হবে এবং তখন এই গার্ড
সচেতনভাবে আপডেট করতে হবে (fail-loud পুরোনো সিমুলেটর কখনোই ফিরবে না)।
"""
from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOMBSTONE_RELPATH = "apps/core/deployment/production_deploy.py"
TOMBSTONE = REPO / TOMBSTONE_RELPATH
TOMBSTONE_MAX_LINES = 40
FORBIDDEN_SURFACE = (
    "class ",
    "async def",
    "asyncio",
    "docker",
    "httpx",
    "yaml",
)
RETIRED_SYMBOLS = (
    "DeploymentManager",
    "ProductionDeploymentSystem",
    "HealthChecker",
    "ImageBuilder",
    "ConfigManager",
    "SecurityHardener",
    "MonitoringIntegrator",
)
IMPORT_MODULE_NAMES = (
    "core.deployment.production_deploy",
    "apps.core.deployment.production_deploy",
)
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
    ".txt", ".sh", ".args",
}


@pytest.mark.tier1
def test_production_deploy_tombstone_has_no_deploy_surface():
    assert TOMBSTONE.is_file(), (
        f"{TOMBSTONE_RELPATH} টুম্বস্টোন-মার্কার হারিয়ে গেছে — ফাইল-অবসেন্স "
        "র্যাচেটে ফেরার সিদ্ধান্ত হলে এই গার্ড সচেতনভাবে আপডেট করতে হবে"
    )
    text = TOMBSTONE.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert len(lines) <= TOMBSTONE_MAX_LINES, (
        f"টুম্বস্টোন {len(lines)} লাইন — সিমুলেটর-কোড পুনরুত্থানের লক্ষণ; "
        f"সর্বোচ্চ {TOMBSTONE_MAX_LINES} লাইন অনুমোদিত"
    )
    assert "TOMBSTONE" in text, "টুম্বস্টোন-মার্কার ডকস্ট্রিং অনুপস্থিত"
    for needle in FORBIDDEN_SURFACE:
        assert needle not in text, (
            f"টুম্বস্টোনে নিষিদ্ধ সারফেস ফিরে এসেছে: {needle!r} — "
            "deploy/rollback কোড এই পাথে আর কখনো ফিরবে না (#2708 Finding 10)"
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
            if rel == TOMBSTONE_RELPATH:
                continue  # টুম্বস্টোন নিজেই — পুরোনো পাথের স্বচ্ছ ঘোষণা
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
        "production_deploy রেফারেন্স ফিরে এসেছে (মৃত সিমুলেটর জীবিত রাখার চেষ্টা): "
        + ", ".join(offenders)
    )


@pytest.mark.tier1
def test_dynamic_import_exposes_no_retired_symbols():
    """importlib-এ টুম্বস্টোন লোড হলেও কোনো রিটায়ার্ড deploy-সিম্বল থাকতে পারে না।"""
    for name in IMPORT_MODULE_NAMES:
        sys.modules.pop(name, None)
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue  # গ্রহণযোগ্য — টেস্ট-পরিবেশে পাথ নাও থাকতে পারে
        for symbol in RETIRED_SYMBOLS:
            assert not hasattr(module, symbol), (
                f"{name}.{symbol} ফিরে এসেছে — মৃত সিমুলেটর পুনরুত্থিত (#2708 Finding 10)"
            )
        assert getattr(module, "__deprecated__", False) is True, (
            f"{name} টুম্বস্টোন-চুক্তি (__deprecated__=True) ভাঙা হয়েছে"
        )
