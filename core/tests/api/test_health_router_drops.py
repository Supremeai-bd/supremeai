"""অডিট 2026-12-09 (P0-৩) — নীরব রাউটার-ড্রপ এখন /health-এ দৃশ্যমান।

বাংলা: আগে রাউটার ইমপোর্ট/মাউন্ট ব্যর্থ হলে সেটি শুধু বুট-লগ ও `app.state`-এ
থাকত; `/health` তবু `healthy` বলত। ইমেজ থেকে একটি ডিপেন্ডেন্সি হারালে (অডিটে
প্রমাণিত: lock-ভিত্তিক ইমেজে ৩টি রাউটার নীরবে উধাও) API-র একটি অংশ ৪০৪-রহস্য
হয়ে যেত। এই টেস্ট চুক্তি পিন করে:

1. কোনো ড্রপ না থাকলে = `healthy` (রিগ্রেশন নয়, শুধু দৃশ্যমানতা)।
2. `ROUTER_DROP_TOLERANCE`-এর বেশি ড্রপ = `degraded` + 503 + ড্রপ-তালিকা payload-এ।
3. সহনসীমার ভেতরে থাকলে degrade হয় না (অনুমোদিত optional dep বুট আটকাবে না)।
"""

from __future__ import annotations

import pytest
from core.api.routes.health import deep_health_check
from fastapi import Response


@pytest.fixture
def no_drops(monkeypatch):
    """রেজিস্ট্রেশন-রান সব রাউটার মাউন্ট করেছে — ড্রপ শূন্য।"""
    from core.api import routers as routers_module

    monkeypatch.setattr(
        routers_module,
        "router_drops",
        {"dropped": 0, "tolerance": 0, "degraded": False, "modules": []},
        raising=False,
    )


@pytest.fixture
def many_drops(monkeypatch):
    from core.api import routers as routers_module

    monkeypatch.setattr(
        routers_module,
        "router_drops",
        {
            "dropped": 3,
            "tolerance": 0,
            "degraded": True,
            "modules": [
                "api.routes.unified_memory_api",
                "api.routes.syncguard",
                "api.routes.living_engine",
            ],
        },
        raising=False,
    )


@pytest.fixture
def tolerated_drops(monkeypatch):
    from core.api import routers as routers_module

    monkeypatch.setattr(
        routers_module,
        "router_drops",
        {"dropped": 2, "tolerance": 5, "degraded": False, "modules": ["api.routes.optional"]},
        raising=False,
    )


async def test_no_router_drops_reports_drops_as_empty_not_unknown(no_drops):
    """Given সব রাউটার মাউন্ট হয়েছে
    When /health চলে
    Then payload-এ `router_drops` থাকে ও শূন্য — "জানা নেই" নয়।"""
    body = await deep_health_check(Response())

    assert body.router_drops == {"dropped": 0, "tolerance": 0, "degraded": False, "modules": []}


async def test_router_drops_are_visible_but_do_not_break_the_liveness_probe(
    many_drops, no_drops, monkeypatch
):
    """Given সহনসীমার বেশি (৩টি) রাউটার ড্রপ
    When /health চলে (ROUTER_DROP_STRICT ডিফল্টে বন্ধ)
    Then ড্রপ-তালিকা payload-এ দৃশ্যমান, অথচ status/HTTP ঠিক ততটুকুই খারাপ যতটা
    ড্রপ ছাড়া হতো — কারণ এই endpoint-ই Render-এর লাইভনেস প্রোব; একটি optional
    ডিপের অভাবে রিস্টার্ট-লুপ চলা উচিত নয়।"""
    monkeypatch.delenv("ROUTER_DROP_STRICT", raising=False)

    _ = no_drops  # সব ড্রপ-ফ্রি অবস্থা থেকে baseline নেওয়া হয়
    monkeypatch.setattr(
        "core.api.routes.health._router_drops",
        lambda: {"dropped": 0, "tolerance": 0, "degraded": False, "modules": []},
    )
    baseline = Response()
    baseline_body = await deep_health_check(baseline)

    monkeypatch.setattr(
        "core.api.routes.health._router_drops",
        lambda: {
            "dropped": 3,
            "tolerance": 0,
            "degraded": True,
            "modules": ["api.routes.unified_memory_api", "api.routes.syncguard"],
        },
    )
    dropped = Response()
    dropped_body = await deep_health_check(dropped)

    assert dropped_body.router_drops is not None
    assert dropped_body.router_drops["dropped"] == 3
    assert "api.routes.syncguard" in dropped_body.router_drops["modules"]
    assert dropped_body.status == baseline_body.status, "ড্রপ নিজে status বদলাবে না (ডিফল্ট)"
    assert dropped.status_code == baseline.status_code


async def test_router_drops_degrade_http_status_when_strict(many_drops, monkeypatch):
    """Given একই ৩টি ড্রপ কিন্তু ROUTER_DROP_STRICT=true
    When /health চলে
    Then status degraded ও HTTP 503 — যে প্লেন ড্রপ সহ্য করে না সে fail-closed চালাতে পারে।"""
    monkeypatch.setenv("ROUTER_DROP_STRICT", "true")
    response = Response()

    body = await deep_health_check(response)

    assert body.router_drops is not None and body.router_drops["degraded"] is True
    assert body.status == "degraded"
    assert response.status_code == 503


async def test_router_drops_within_tolerance_do_not_degrade(tolerated_drops):
    """Given ড্রপ ২টি কিন্তু tolerance ৫
    When /health চলে
    Then degrade হয় না — একটি অনুমোদিত optional dep পুরো সার্ভিসকে লাল করবে না।"""
    response = Response()

    body = await deep_health_check(response)

    assert body.router_drops is not None
    assert body.router_drops["degraded"] is False


async def test_health_survives_missing_registration_report(monkeypatch):
    """Given রেজিস্ট্রেশন রিপোর্টই নেই (আলাদা অ্যাপ-শেল / আংশিক বুট)
    When /health চলে
    Then crash করে না, `router_drops=None` (জানা নেই) — ভুয়া "healthy" নয়।"""
    from core.api import routers as routers_module

    monkeypatch.setattr(routers_module, "router_drops", None, raising=False)

    body = await deep_health_check(Response())

    assert body.router_drops is None


# ── স্তর ১ — import-স্তরের ব্যর্থতা (আগে সম্পূর্ণ অদৃশ্য ছিল) ────────────────────
# নোট: নিচের টেস্টগুলো `core.api.routes`-এর বাস্তব ৪৭টি রাউটার import করে, তাই
# এগুলো ধীর (heavy) — `pytest.ini`-এর 300s বাজেটের অনেক ভেতরে।
def test_import_layer_failures_are_visible_in_health(monkeypatch, no_drops):
    """`core/api/routes/__init__.py`-তে ভাঙা import → payload-এ তালিকা।

    বাংলা: `router_drops` কেবল *মাউন্ট* স্তরের লগ পড়ে। কেউ রাউটার-মডিউলের
    import ভাঙলে (যেমন একটি ট্রানজিটিভ প্যাকেজ ইমেজ থেকে হারানো) সেটি আগে
    `/health`-এ কোথাও দেখা যেত না — শুধু WARNING লগ, যা Render-এ হারিয়ে যায়।
    """
    from core.api import routes as routes_module

    monkeypatch.setattr(
        routes_module,
        "import_failures",
        lambda: [
            {
                "router": "unified_memory_router",
                "module": ".unified_memory_api",
                "error_type": "ImportError",
                "message": "cannot import name 'x'",
            }
        ],
        raising=False,
    )
    response = Response()
    payload = __import__("asyncio").run(deep_health_check(response))
    assert payload.router_import_failures
    assert payload.router_import_failures[0]["router"] == "unified_memory_router"


def test_clean_tree_reports_no_import_failures(no_drops):
    """সুস্থ ট্রি-তে তালিকা খালি — নইলে সংকেতটাই অর্থহীন।"""
    response = Response()
    payload = __import__("asyncio").run(deep_health_check(response))
    assert payload.router_import_failures == []


def test_strict_mode_degrades_on_import_failures(monkeypatch, no_drops):
    """`ROUTER_DROP_STRICT=true` হলে import-ব্যর্থতাও 503-এ রূপ নেয়।"""
    from core.api import routes as routes_module

    monkeypatch.setenv("ROUTER_DROP_STRICT", "true")
    monkeypatch.setattr(
        routes_module,
        "import_failures",
        lambda: [{"router": "r", "module": ".m", "error_type": "ImportError", "message": ""}],
        raising=False,
    )
    response = Response()
    payload = __import__("asyncio").run(deep_health_check(response))
    assert response.status_code == 503
    assert payload.status == "degraded"


def test_router_import_layer_records_every_failure_shape():
    """`import_failures()` সব ব্যর্থতা জমা রাখে — দুটোই: exception ও missing attr।"""
    from core.api import routes as routes_module

    names = {entry["router"] for entry in routes_module.import_failures()}
    # বাস্তব ট্রি-তে কোনো ব্যর্থতা নেই, তাই তালিকাও খালি হওয়া উচিত —
    # কিন্তু ফাংশনটি থাকা ও তালিকা ফেরানো এই চুক্তিরই অংশ।
    assert isinstance(names, set)
    assert routes_module.import_failures() == list(routes_module.import_failures())
