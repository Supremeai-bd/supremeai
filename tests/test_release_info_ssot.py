"""SSOT `/release` parity tests — issues #1050, #1060, #1046.

বাংলা মন্তব্য: আগে ৪টি স্বাধীন `/release` ইমপ্ল ছিল (ভিন্ন কমিট-env ক্রম),
gateway-র started_at প্রতি-কল now() ছিল, আর frontend_compat-এ জাল SHA-ফলব্যাক
("619bad0") ছিল। এই টেস্টগুলো রুট-ফিক্স (core/release_info.py SSOT) গেট করে।
"""

from __future__ import annotations

import importlib
import pathlib

import pytest

from core import release_info
from core.release_info import build_release_payload, resolve_commit

_ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _clean_commit_env(monkeypatch):
    for key in release_info.COMMIT_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


# ── #1060: started_at প্রসেস-স্টার্ট, প্রতি-কল now() নয় ─────────────────────────
def test_started_at_is_stable_across_calls():
    first = build_release_payload()["started_at"]
    second = build_release_payload()["started_at"]
    assert first == second, "started_at প্রতি-কলে বদলাচ্ছে — #1060 বাগ ফিরে এসেছে"


def test_started_at_is_iso_utc_format():
    value = build_release_payload()["started_at"]
    assert value.endswith("Z") and "T" in value and len(value) == 20


# ── #1050: একীভূত কমিট-রেজোলিউশন + ক্যানোনিকাল কী-ক্রম ─────────────────────────
def test_commit_resolution_follows_single_unified_order(monkeypatch):
    monkeypatch.setenv("APP_COMMIT", "a" * 40)
    monkeypatch.setenv("COMMIT_SHA", "b" * 40)
    # আগে health_routes APP_COMMIT-কে আগে দেখত, gateway COMMIT_SHA — এখন এক ক্রম:
    assert resolve_commit() == "b" * 40
    monkeypatch.setenv("GITHUB_SHA", "c" * 40)
    assert resolve_commit() == "c" * 40
    monkeypatch.setenv("RENDER_GIT_COMMIT", "d" * 40)
    assert resolve_commit() == "d" * 40  # সর্বোচ্চ-অগ্রাধিকার Render সোর্স


def test_commit_filters_literal_unknown_sentinel(monkeypatch):
    monkeypatch.setenv("RENDER_GIT_COMMIT", "unknown")
    monkeypatch.setenv("COMMIT_SHA", "b" * 40)
    assert resolve_commit() == "b" * 40


def test_payload_key_order_is_canonical_and_stable():
    payload = build_release_payload(role="worker", capabilities={"gateway": "registered"})
    assert list(payload.keys()) == [
        "service",
        "environment",
        "commit",
        "build_id",
        "started_at",
        "role",
        "capabilities",
    ]


def test_optional_fields_absent_when_not_provided():
    assert "role" not in build_release_payload()
    assert "capabilities" not in build_release_payload()


# ── #1046: জাল SHA-ফলব্যাক নির্মূল — সৎ খালি ফলব্যাক ────────────────────────────
def test_commit_fallback_is_honest_empty_string():
    assert resolve_commit() == "", "অজানা কমিটে জাল SHA রিপোর্ট করা যাবে না"


def test_fake_sha_fallback_eradicated_from_source():
    """#1046 — jাল SHA-ফলব্যাক কোথাও ফিরে আসতে পারবে না।

    বাংলা মন্তব্য (#2079): control-plane overview-টি এখন
    ``gateway/service/compat/control_plane.py``-এ; ফ্যাসাড শুধু spine + ordered
    transplant। তাই গার্ডটা দুটো ঘরই দেখে — assertion দুর্বল হয়নি, বরং নতুন ঠিকানাটাও
    ঢুকেছে (আগে শুধু ফ্যাসাড দেখত, আর কোড সরালে গার্ডটা অন্ধ হয়ে যেত)।
    """
    sources = {
        "facade": (_ROOT / "apps/gateway/service/frontend_compat.py"),
        "control-plane domain": (_ROOT / "apps/gateway/service/compat/control_plane.py"),
    }
    for origin, path in sources.items():
        text = path.read_text(encoding="utf-8")
        assert "619bad0" not in text, f"{origin}: fabricated SHA fallback came back"
    combined = "".join(p.read_text(encoding="utf-8") for p in sources.values())
    assert "resolve_commit()" in combined, "the release surfaces must delegate to the SSOT"
    assert "resolve_commit()" in sources["control-plane domain"].read_text(encoding="utf-8"), (
        "control-plane overview must keep delegating to release_info.resolve_commit()"
    )


# ── #1050: চারটি রুট-সারফেস এখন SSOT-ডেলিগেট ────────────────────────────────────
@pytest.mark.parametrize(
    "relpath",
    [
        "apps/core/api/routes/health_routes.py",  # #2199: routes live with the other route modules
        "apps/core/execution/worker_service.py",
        "apps/core/services/brain/main.py",
        "apps/gateway/service/app.py",
    ],
)
def test_every_release_surface_delegates_to_ssot(relpath):
    source = (_ROOT / relpath).read_text(encoding="utf-8")
    assert "build_release_payload(" in source, f"{relpath} এখনো স্বাধীন /release ইমপ্ল ধরে রেখেছে"


def test_health_routes_release_route_uses_ssot_payload(monkeypatch):
    monkeypatch.setenv("RENDER_GIT_COMMIT", "a" * 40)
    health_routes = importlib.import_module("core.api.routes.health_routes")
    import asyncio

    payload = asyncio.run(health_routes.release_info())
    assert payload["commit"] == "a" * 40
    assert payload["capabilities"]["gateway"] == "unknown"  # সৎ-ডিফল্ট অপরিবর্তিত
    assert list(payload.keys()) == [
        "service",
        "environment",
        "commit",
        "build_id",
        "started_at",
        "capabilities",
    ]
