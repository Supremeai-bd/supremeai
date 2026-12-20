"""Full-coverage tests for api/routes/admin_routes.py (Task 7-c).

Strategy:
    - Minimal FastAPI app mounting ONLY admin_routes.router (no core.app).
    - Redis is faked with fakeredis (async) injected on the shared
      ``redis_manager`` singleton (monkeypatch restores it).
    - Admin identity: the test auth-bypass dependency (ALLOW_TEST_AUTH_BYPASS=true
      from conftest) for the Depends()-guarded endpoints.

Coverage targets: the services-backed observability endpoints, the admin gate, and
(#1580) a pin that the removed Firebase admin-login routes stay unmounted.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("fakeredis", reason="fakeredis not installed")  # skip before any fakeredis use
import fakeredis.aioredis
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from core.cache.redis_manager import redis_manager

# ─────────────────────────────────── fixtures ─────────────────────────────────


@pytest_asyncio.fixture
async def admin_env(monkeypatch):
    """Minimal app mounting ONLY admin_routes.router + fakeredis on the shared manager."""
    import api.routes.admin_routes as ar

    fake = fakeredis.aioredis.FakeRedis()
    monkeypatch.setattr(redis_manager, "_client", fake)

    app = FastAPI()
    app.include_router(ar.router)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http, None, fake

    app.dependency_overrides.clear()


# বাংলা মন্তব্য (#1580, owner সিদ্ধান্ত): Firebase/Firestore admin-login পথ (firebase-login,
# TOTP setup/verify/recover, Redis trusted-browser) production কোড থেকে সরানো হয়েছে — তাই সেই
# feature-এর টেস্ট-শ্রেণিগুলোও সরানো হলো। সরানো রুট যেন আর mounted না থাকে তা
# `test_removed_firebase_admin_login_routes_are_gone` পিন করে।


@pytest.mark.unit
class TestObservabilityEndpoints:
    @pytest_asyncio.fixture
    async def svc_env(self, admin_env, monkeypatch):
        http, _, _ = admin_env
        import api.routes.admin_routes as ar

        services = SimpleNamespace(
            parallel_router=SimpleNamespace(
                get_distribution_stats=lambda: {"openai": 3, "gemini": 1},
                PROVIDERS={
                    "openai": {"current_requests": 3, "status": "active"},
                    "gemini": {"current_requests": 1, "status": "paused"},
                },
            ),
            gcp_router=SimpleNamespace(health_check=lambda timeout: {"ok": True}),
            verification_queue=SimpleNamespace(provider="firestore", stats=lambda: {"queued": 2}),
            gcp_pubsub_queue=SimpleNamespace(provider="pubsub", stats=lambda: {"published": 5}),
            cloud_function_client=SimpleNamespace(get_config=lambda: {"region": "us-central1"}),
            rules_engine=SimpleNamespace(
                rules={"max_tokens": 4096},
                save_rules=lambda rules: True,
            ),
        )
        monkeypatch.setattr(ar, "services", services)
        return http, services

    async def test_cloud_distribution(self, svc_env):
        http, _ = svc_env
        resp = await http.get("/admin/cloud-distribution")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_requests"] == 4
        assert body["active_providers"] == 1
        assert body["strategy"] == "parallel_active_active"

    async def test_gcp_health_and_queue_stats(self, svc_env):
        http, _ = svc_env
        health = await http.get("/gcp/health")
        assert health.status_code == 200
        assert health.json()["cloud_run"] == {"ok": True}
        stats = await http.get("/gcp/verification-queue/stats")
        assert stats.json() == {"queued": 2}
        pubsub = await http.get("/gcp/pubsub/stats")
        assert pubsub.json() == {"published": 5}

    async def test_rules_get_and_post(self, svc_env):
        http, _ = svc_env
        got = await http.get("/admin/rules")
        assert got.json() == {"max_tokens": 4096}
        posted = await http.post("/admin/rules", json={"rules": {"a": 1}})
        assert posted.json() == {"status": "success"}

    async def test_rules_post_failure_status(self, svc_env, monkeypatch):
        http, services = svc_env
        services.rules_engine.save_rules = lambda rules: False
        posted = await http.post("/admin/rules", json={"rules": {"a": 1}})
        assert posted.json()["status"] == "error"
        empty = await http.post("/admin/rules", json={})
        assert empty.json()["status"] == "error"

    async def test_free_tier_endpoints(self, svc_env, monkeypatch):
        http, _ = svc_env

        class FakeTracker:
            def get_status(self):
                return {"overall": "ok"}

            def get_provider_status(self, provider):
                if provider == "openai":
                    return {"provider": "openai", "paused": False}
                return None

            def mark_rate_limited(self, provider, pause_seconds=60):
                self.paused = (provider, pause_seconds)

            def override_limits(self, provider, limits):
                self.overridden = (provider, limits)

        tracker = FakeTracker()
        monkeypatch.setattr("core.llm.free_tier_tracker.get_tracker", lambda: tracker)
        status = await http.get("/admin/free-tier-status")
        assert status.json() == {"overall": "ok"}
        provider_ok = await http.get("/admin/free-tier-status/openai")
        assert provider_ok.json()["provider"] == "openai"
        provider_404 = await http.get("/admin/free-tier-status/nope")
        assert provider_404.status_code == 404
        pause = await http.post("/admin/free-tier-pause/openai", json={"seconds": 30})
        assert pause.json() == {"status": "paused", "provider": "openai", "seconds": 30.0}
        override = await http.post("/admin/free-tier-override/openai", json={"rpm": 5})
        assert override.json()["new_limits"] == {"rpm": 5}
        assert tracker.overridden == ("openai", {"rpm": 5})

    async def test_token_budget_stats(self, svc_env, monkeypatch):
        http, _ = svc_env
        monkeypatch.setattr(
            "core.llm.token_budget.get_budget_manager",
            lambda: SimpleNamespace(get_stats=lambda: {"budget": 1000}),
        )
        resp = await http.get("/admin/token-budget-stats")
        assert resp.json() == {"budget": 1000}

    async def test_skills_catalog(self, svc_env):
        http, _ = svc_env
        resp = await http.get("/skills")
        assert resp.status_code == 200
        skills = resp.json()
        assert set(skills) == {"web_scraper", "csv_exporter"}

    async def test_admin_gate_blocks_non_admin_role(self, admin_env):
        """get_current_admin 403 branch via a non-admin bypass payload."""
        from api.dependencies import get_current_user_token

        http, _, _ = admin_env

        def non_admin():
            return {"sub": "user@x.com", "role": "user"}

        http._transport.app.dependency_overrides[get_current_user_token] = non_admin
        try:
            resp = await http.get("/admin/rules")
        finally:
            http._transport.app.dependency_overrides.pop(get_current_user_token, None)
        assert resp.status_code == 403


@pytest.mark.unit
@pytest.mark.parametrize(
    "path",
    [
        "/api/admin/firebase-login",
        "/api/admin/firebase-totp-setup",
        "/api/admin/firebase-totp-recover",
        "/api/admin/firebase-totp-verify",
        "/admin/trusted-browsers",
    ],
)
async def test_removed_firebase_admin_login_routes_are_gone(admin_env, path):
    """বাংলা: সরানো pre-auth admin-login রুট ফিরে এলে (mock-token bypass surface সহ) টেস্ট লাল হবে।"""
    import api.routes.admin_routes as ar

    http, _, _ = admin_env
    assert (await http.post(path, json={"id_token": "mock-admin-token"})).status_code == 404
    mounted = {getattr(r, "path", "") for r in ar.router.routes}
    assert path not in mounted
    for gone in ("admin_firebase_login", "_mock_token_allowed", "_issue_trusted_browser"):
        assert not hasattr(ar, gone)
