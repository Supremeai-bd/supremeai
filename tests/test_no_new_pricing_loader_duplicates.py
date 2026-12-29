"""#2907-ধারা (R2): নতুন duplicate pricing_tiers.json loader আটকানোর ratchet guard.

বাংলা মন্তব্য: আগের রানে (Tower Job-1 audit, PR #2908) প্রমাণিত হয়েছিল যে
`pricing_tiers.json` লোডের ৩টি আলাদা বাস্তবায়ন ছিল — billing_plans ও plans_ssot
নিজস্ব path/env logic কপি করে রেখেছিল, ফলে `PRICING_TIERS_PATH` env override
সেট করলে checkout price ও plan-limit দুই ভিন্ন ফাইল পড়ত (silent drift)।
দুটি duplicate loader এখন হার্ড-কাট হয়ে SSOT-তে delegate করে (PR #2908 merged)।

এই guard Rule 16 (Single Shared Capability) + Rule 17 (Learn From Mistakes:
অটোমেটেড চেক বসানো যাতে একই ভুল আর না ঘটে) বাস্তবায়ন করে — `tests/
test_no_new_handrolled_retry.py` এর ratchet কনভেনশন অনুসরণ করে:

নিয়ম:
  * Ratchet 1 (env override): `os.getenv("PRICING_TIERS_PATH")` /
    `os.environ.get("PRICING_TIERS_PATH")` শুধু SSOT loader
    (`apps/core/services/billing/pricing_tiers_ssot.py`) থাকতে পারবে।
  * Ratchet 2 (loader literal): কোটেড লিটারাল `"pricing_tiers.json"` কেবল
    SSOT ফাইলে — নতুন ফাইলে এই লিটারাল মানেই সম্ভবত নতুন duplicate loader।
  * Regression 3 (delegate অক্ষত): billing_plans.py ও plans_ssot.py-তে
    SSOT import বিদ্যমান থাকতে হবে — কেউ এটা সরিয়ে আবার নিজস্ব loader বসালে CI fail।
  * snapshot exact-match: নতুন ফাইল = fail (SSOT delegate ব্যবহার করো);
    SSOT ফাইল মুছে ফেলা = fail — snapshot ইচ্ছাকৃতভাবে shrink করতে হবে।
  * test/docs/__pycache__ ফাইল গণনা হয় না; docs ও কমেন্টে কোট-ছাড়া উল্লেখ ধরা হয় না।
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
# বাংলা: প্রমাণিত লেআউট — runtime কোড apps/ তে, ops স্ক্রিপ্ট ops/ তে
# (GitHub Contents API দিয়ে apps/core/... পথ যাচাইকৃত; 'core/...' রুট এখানে নেই)।
ROOTS = ("apps", "ops", "infra")
EXCLUDE_PARTS = {
    "tests", "test", "docs", "__pycache__", "node_modules", ".venv", "venv",
    "dist", "build", ".git", "examples", "public-mirror",
}
SSOT_REL = "apps/core/services/billing/pricing_tiers_ssot.py"
# বাংলা: এই দুই consumer আজ SSOT-তে delegate করে (PR #2908) — এদের delegate
# import অক্ষত থাকতে হবে; নতুন consumer যোগ করলে এই DELEGATES-এ যোগ করো।
DELEGATES = {
    "apps/core/services/billing/billing_plans.py": "from .pricing_tiers_ssot import load_pricing_tiers",
    "apps/core/services/plans_ssot.py": "from .billing.pricing_tiers_ssot import load_pricing_tiers",
}

RE_ENV_OVERRIDE = re.compile(
    r"""os\.(?:getenv|environ\.get)\(\s*["']PRICING_TIERS_PATH["']"""
)
RE_LOADER_LITERAL = re.compile(r"""["']pricing_tiers\.json["']""")


def _iter_prod_files():
    """prod (non-test/non-doc) পাইথন ফাইলের তালিকা — ব্যর্থ ফাইলে ক্র্যাশ নয়।"""
    for root in ROOTS:
        base = REPO_ROOT / root
        if not base.exists():
            continue
        for path in base.rglob("*.py"):
            if any(part in EXCLUDE_PARTS for part in path.parts):
                continue
            yield path


def _read_text(path: Path) -> str | None:
    """অপঠনযোগ্য ফাইল inventory ভাঙবে না।"""
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None


def test_pricing_env_override_stays_in_ssot():
    """Ratchet 1: PRICING_TIERS_PATH env-override call শুধু SSOT loader-এ।"""
    hits: list[str] = []
    for path in _iter_prod_files():
        text = _read_text(path)
        if text is None:
            continue
        if RE_ENV_OVERRIDE.search(text):
            hits.append(path.relative_to(REPO_ROOT).as_posix())
    expected = {SSOT_REL}
    missing = expected - set(hits)
    extra = set(hits) - expected
    assert not missing, (
        f"SSOT loader ফাইল মুছে গেছে বা path বদলেছে: {missing} — "
        "ratchet snapshot সচেতনভাবে আপডেট করো (pricing_tiers_ssot.py একমাত্র env-override স্থান)"
    )
    assert not extra, (
        f"নতুন duplicate env-override পাওয়া গেছে: {extra} — "
        "pricing_tiers.json পড়তে চাইলে apps/core/services/billing/pricing_tiers_ssot.load_pricing_tiers() "
        "delegate করো (Rule 16: Single Shared Capability; PR #2908 দেখো)"
    )


def test_pricing_loader_literal_stays_in_ssot():
    """Ratchet 2: কোটেড 'pricing_tiers.json' লিটারাল শুধু SSOT ফাইলে।"""
    hits: list[str] = []
    for path in _iter_prod_files():
        text = _read_text(path)
        if text is None:
            continue
        if RE_LOADER_LITERAL.search(text):
            hits.append(path.relative_to(REPO_ROOT).as_posix())
    expected = {SSOT_REL}
    missing = expected - set(hits)
    extra = set(hits) - expected
    assert not missing, (
        f"SSOT loader লিটারাল অনুপস্থিত/সরানো হয়েছে: {missing} — "
        "snapshot সচেতনভাবে shrink করো (ratchet hygiene)"
    )
    assert not extra, (
        f"নতুন pricing_tiers.json লিটারাল বহনকারী ফাইল: {extra} — "
        "এটা সম্ভবত নতুন duplicate loader; বিদ্যমান SSOT "
        "(apps/core/services/billing/pricing_tiers_ssot.py) delegate করো (#2907/#2908)"
    )


def test_delegate_imports_survive_in_consumers():
    """Regression 3: billing_plans ও plans_ssot আজও SSOT-তে delegate করছে।"""
    for rel, import_line in DELEGATES.items():
        path = REPO_ROOT / rel
        assert path.exists(), (
            f"SSOT delegate consumer অনুপস্থিত: {rel} — "
            "সচেতনভাবে snapshot আপডেট করো (DELEGATES dict)"
        )
        text = _read_text(path) or ""
        assert import_line in text, (
            f"{rel} থেকে SSOT delegate import সরানো হয়েছে ('{import_line}') — "
            "নিজস্ব loader আবার বসালে silent drift ফিরে আসবে; "
            "pricing_tiers_ssot.load_pricing_tiers() delegate অক্ষত রাখো (#2907/#2908)"
        )
