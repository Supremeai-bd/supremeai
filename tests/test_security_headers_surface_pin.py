"""# বাংলা মন্তব্য (অডিট 2026-12-30, round-3): core (HTML app) ও gateway (JSON API)
দুই সারফেসের security-header নীতি ইচ্ছাকৃতভাবে ভিন্ন (CSP posture আলাদা),
কিন্তু **বেসলাইন header-সেট** দুই সারফেসেই একই নামে থাকতে হবে। এই পিন-টেস্ট
প্রতি সারফেসের header-নামের সেট লক করে — কেউ HSTS/XFO/XCTO বাদ দিলে বা নতুন
header যোগ করলে সচেতন সিদ্ধান্ত হিসেবে এখানে দেখা যাবে (নীরব drift নয়)।"""

from __future__ import annotations

from core.middleware.security import SECURITY_HEADERS as CORE_HEADERS
from gateway.middleware.security_headers import SECURITY_HEADERS as GATEWAY_HEADERS

# দুই সারফেসেই বাধ্যতামূলক বেসলাইন (নাম) — মান সারফেস-ভেদে ভিন্ন হতে পারে
BASELINE = {
    "Strict-Transport-Security",
    "X-Content-Type-Options",
    "X-Frame-Options",
    "Content-Security-Policy",
    "Referrer-Policy",
    "Permissions-Policy",
}
CORE_EXACT = BASELINE | {"X-XSS-Protection"}
GATEWAY_EXACT = BASELINE


def test_core_surface_pins_baseline_header_set() -> None:
    assert set(CORE_HEADERS) == CORE_EXACT
    assert CORE_HEADERS["X-Frame-Options"] == "DENY"
    assert "max-age=" in CORE_HEADERS["Strict-Transport-Security"]
    assert "script-src 'self'" in CORE_HEADERS["Content-Security-Policy"]


def test_gateway_surface_pins_baseline_header_set() -> None:
    assert set(GATEWAY_HEADERS) == GATEWAY_EXACT
    assert GATEWAY_HEADERS["X-Frame-Options"] == "DENY"
    assert "max-age=" in GATEWAY_HEADERS["Strict-Transport-Security"]
    assert GATEWAY_HEADERS["Content-Security-Policy"].startswith("default-src 'none'")


def test_both_surfaces_agree_on_shared_baseline_names() -> None:
    missing_core = BASELINE - set(CORE_HEADERS)
    missing_gateway = BASELINE - set(GATEWAY_HEADERS)
    assert not missing_core and not missing_gateway, (
        f"baseline header missing — core: {sorted(missing_core)}, gateway: {sorted(missing_gateway)}"
    )
