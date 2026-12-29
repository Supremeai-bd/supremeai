"""Cloud-mesh kill-switch (২০২৬-১২-২৯ audit P0) — store, router, endpoints, chat gate।

আগে cloud_mesh kill-switch ছিল খালি stub (শুধু success return)। এই টেস্ট
প্রমাণ করে: flag store-এ বসে, ParallelCloudRouter killed provider বাছাই
থেকে বাদ দেয়, endpoint গুলো আসল state জানায়, আর DEFCON 1 / global kill
chat gate-এ 503 দেয়।
"""

import pytest
from core.brain import cloud_kill_switch as store
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient


class _UnconfiguredUpstash:
    configured = False

    def get(self, key):
        return None

    def set(self, key, value, ex=None):
        return False


@pytest.fixture(autouse=True)
def _hermetic_store(monkeypatch):
    """Backend network ছাড়া in-process fallback পথেই টেস্ট (CI-safe)।"""
    monkeypatch.setattr(store, "_get_upstash", lambda: _UnconfiguredUpstash())
    monkeypatch.setattr(store, "_get_redis", lambda: None)
    monkeypatch.delenv("SUPREMEAI_KILLED_NODES", raising=False)
    store._reset_in_memory_for_tests()
    yield
    store._reset_in_memory_for_tests()


# ── Store unit ──────────────────────────────────────────────────────────────


def test_set_and_clear_killed_node():
    result = store.set_killed("render", reason="test")
    assert result["killed"] is True
    assert result["effective_weight"] == 0.0
    assert store.is_killed("render") is True
    assert store.is_killed("railway") is False
    assert store.list_killed() == ["render"]

    cleared = store.clear_killed("render")
    assert cleared["killed"] is False
    assert store.is_killed("render") is False


def test_global_kill_aliases():
    store.set_killed("*")
    assert store.is_global_killed() is True
    assert store.is_killed("anything") is True
    store.clear_killed("all")
    assert store.is_global_killed() is False


def test_env_seed_cannot_be_cleared_by_api(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_KILLED_NODES", "railway")
    assert store.is_killed("railway") is True
    result = store.clear_killed("railway")
    assert result["env_pinned"] is True
    assert result["killed"] is True  # env যতদিন আছে ততদিন killed-ই


def test_defcon_levels():
    assert store.get_defcon() is None
    assert store.maintenance_mode() is False
    store.set_defcon(1)
    assert store.maintenance_mode() is True
    store.set_defcon(5)
    assert store.maintenance_mode() is False
    with pytest.raises(ValueError):
        store.set_defcon(9)


def test_blank_node_rejected():
    with pytest.raises(ValueError):
        store.set_killed("  ")


# ── ParallelCloudRouter integration ─────────────────────────────────────────


@pytest.fixture
def _router_env(monkeypatch):
    from core.brain.parallel_cloud_router import ParallelCloudRouter

    monkeypatch.setattr("redis.from_url", lambda *a, **k: None)
    monkeypatch.setattr(
        ParallelCloudRouter, "_health_check_all", lambda self, force=False: None
    )
    saved = {
        name: (cfg.get("url"), cfg.get("status"), cfg.get("latency_ms"))
        for name, cfg in ParallelCloudRouter.PROVIDERS.items()
    }
    for cfg in ParallelCloudRouter.PROVIDERS.values():
        cfg["url"] = "http://127.0.0.1:8000"
        cfg["status"] = "active"
        cfg["latency_ms"] = 100.0
    yield ParallelCloudRouter
    for name, (url, status, lat) in saved.items():
        ParallelCloudRouter.PROVIDERS[name]["url"] = url
        ParallelCloudRouter.PROVIDERS[name]["status"] = status
        ParallelCloudRouter.PROVIDERS[name]["latency_ms"] = lat


def test_killed_provider_never_selected(_router_env):
    router = _router_env()
    router.kill_provider("render")
    for _ in range(60):
        assert router.get_provider_for_request() != "render"
    stats = router.get_distribution_stats()
    assert stats["render"]["killed"] is True
    assert stats["render"]["effective_weight"] == 0.0


def test_all_providers_killed_raises(_router_env):
    router = _router_env()
    for name in ("gcp_cloud_run", "railway", "render"):
        router.kill_provider(name)
    with pytest.raises(RuntimeError, match="kill-switched"):
        router.get_provider_for_request()


# ── cloud_mesh endpoints ────────────────────────────────────────────────────


def _make_client(admin: bool = True):
    from core.api.dependencies import get_current_admin
    from core.api.routes.cloud_mesh import router

    app = FastAPI()
    app.include_router(router)
    if admin:
        app.dependency_overrides[get_current_admin] = lambda: {
            "role": "admin",
            "sub": "test-admin",
        }
    return TestClient(app, raise_server_exceptions=False)


def test_kill_switch_endpoints_require_admin(monkeypatch):
    # apps/core/conftest-এর import-time test-auth bypass combined run-এ
    # লিক হয় — anon টেস্টে সেটা বন্ধ করা দরকার। settings field
    # import-time-এ capture হয় বলে settings-ও patch করতে হয়।
    from core.config import settings

    monkeypatch.delenv("ALLOW_TEST_AUTH_BYPASS", raising=False)
    monkeypatch.setattr(settings, "allow_test_auth_bypass", False)
    client = _make_client(admin=False)
    assert client.post("/api/admin/cloud-mesh/kill-switch", json={"target_node": "render"}).status_code in (401, 403)


def test_kill_restore_status_flow():
    client = _make_client()
    res = client.post("/api/admin/cloud-mesh/kill-switch", json={"target_node": "render"})
    assert res.status_code == 200
    body = res.json()
    assert body["killed"] is True
    assert body["effective_weight"] == 0.0
    assert store.is_killed("render") is True

    status = client.get("/api/admin/cloud-mesh/kill-switch/status")
    assert status.status_code == 200
    data = status.json()
    assert data["killed_nodes"] == ["render"]
    assert data["providers"]["render"]["killed"] is True
    assert data["providers"]["render"]["effective_weight"] == 0.0

    restored = client.post(
        "/api/admin/cloud-mesh/kill-switch/restore", json={"target_node": "render"}
    )
    assert restored.status_code == 200
    assert restored.json()["killed"] is False
    assert store.is_killed("render") is False


def test_kill_switch_blank_node_400():
    client = _make_client()
    res = client.post("/api/admin/cloud-mesh/kill-switch", json={"target_node": "  "})
    assert res.status_code == 400


def test_global_kill_via_endpoint():
    client = _make_client()
    client.post("/api/admin/cloud-mesh/kill-switch", json={"target_node": "*"})
    assert store.is_global_killed() is True
    status = client.get("/api/admin/cloud-mesh/kill-switch/status").json()
    assert status["global_killed"] is True
    assert status["providers"]["railway"]["effective_weight"] == 0.0


def test_defcon_endpoint_controls_maintenance():
    client = _make_client()
    res = client.post("/api/admin/cloud-mesh/defcon", json={"level": 1, "reason": "test"})
    assert res.status_code == 200
    assert res.json()["maintenance_mode"] is True
    assert store.maintenance_mode() is True
    bad = client.post("/api/admin/cloud-mesh/defcon", json={"level": 9, "reason": "x"})
    assert bad.status_code == 400


def test_purge_cache_reports_real_count(monkeypatch):
    import core.cache.intelligent_cache as ic

    class _FakeCache:
        def invalidate(self, pattern="*"):
            assert pattern == "*"
            return 7

    monkeypatch.setattr(ic, "get_cache", lambda *a, **k: _FakeCache())
    client = _make_client()
    res = client.post("/api/admin/cloud-mesh/purge-cache")
    assert res.status_code == 200
    assert res.json()["purged_entries"] == 7


async def test_rotate_keys_resets_pool_cooldowns():
    from core.llm.llm_gateway.registry import _provider_key_pool

    await _provider_key_pool.mark_error("gemini", "bad-key", 401)
    assert await _provider_key_pool.is_cooling("gemini", "bad-key") is True
    reset = await _provider_key_pool.reset_provider_cooldowns("gemini")
    assert reset["cooldowns_cleared"] >= 1
    assert await _provider_key_pool.is_cooling("gemini", "bad-key") is False


# ── Chat gate ───────────────────────────────────────────────────────────────


def test_chat_gate_blocks_on_global_kill_and_defcon1():
    from core.api.routes.stream_chat_sse import _enforce_kill_switch

    _enforce_kill_switch()  # default: কোনো block নেই

    store.set_killed("*")
    with pytest.raises(HTTPException) as exc_info:
        _enforce_kill_switch()
    assert exc_info.value.status_code == 503
    store.clear_killed("*")

    store.set_defcon(1)
    with pytest.raises(HTTPException) as exc_info:
        _enforce_kill_switch()
    assert exc_info.value.status_code == 503
    store.set_defcon(5)
    _enforce_kill_switch()
