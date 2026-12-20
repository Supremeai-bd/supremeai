"""#1580: health-check registry must not leak across tests.

বাংলা: app lifespan গ্লোবাল `core.api.routes.health_routes._checks`-এ "database"/"memory" চেক যোগ করে।
core/tests/conftest.py-এর autouse `_isolate_health_check_registry` প্রতিটি টেস্টের পর
রেজিস্ট্রি ফিরিয়ে দেয়; না দিলে পরের lifespan-হীন `TestClient(app)` টেস্ট সেই চেক উত্তরাধিকার
সূত্রে পায় এবং CI-তে (DB নেই) /health 503 হয় — full-suite-এ অর্ডার-নির্ভর red।
দুটি টেস্ট ফাইল-ক্রমে চলে (pytest ডিফল্ট); দ্বিতীয়টি প্রথমটির leak না থাকা যাচাই করে।
"""

from __future__ import annotations

from fastapi.testclient import TestClient

import core.api.routes.health_routes as hr
from core.app import app


def test_1_lifespan_registers_checks():
    with TestClient(app) as client:
        client.get("/health")
        assert {"database", "memory"} <= {c.name for c in hr._checks}


def test_2_registry_restored_after_lifespan_test():
    names = [c.name for c in hr._checks]
    assert "database" not in names and "memory" not in names, names
    assert hr._health_cache_payload is None


def test_3_module_scoped_lifespan_fixture_does_not_leak_into_next_module():
    """test_studio_compat-এর মতো module-scoped lifespan fixture-ও পরের মডিউলে leak করবে না —
    এই মডিউলের কোনো module fixture lifespan চালায়নি, তাই রেজিস্ট্রি খালি থাকতে হবে।"""
    assert [c.name for c in hr._checks] == []
