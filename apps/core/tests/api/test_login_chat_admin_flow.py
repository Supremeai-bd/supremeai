"""বাংলা: actual login/JWT/middleware→chat/task/admin→refresh/logout flow; live account নয়।"""

from __future__ import annotations

import collections
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import jwt
import pytest

# বাংলা মন্তব্য (prod-audit P1-8): fakeredis না থাকলে পুরো collection ভাঙত (module-level
# import error); sibling test গুলোর মতো graceful skip করুন।
pytest.importorskip("fakeredis", reason="fakeredis not installed (session-flow test needs it)")

import fakeredis.aioredis
from core import security
from core.adaptive_engine import _store
from core.api import dependencies
from core.api.routes import admin, auth, chat
from core.cache.redis_manager import redis_manager
from core.orchestration import conversation_orchestrator as orchestration
from core.security.authentication.auth_middleware import AuthMiddleware
from core.security.tool_gateway import ToolPolicyGateway
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ADMIN_EMAIL = "platform@example.com"
USERS = {
    "alice@example.com": ("provider-alice", {}),
    "bob@example.com": ("provider-bob", {}),
    ADMIN_EMAIL: ("provider-platform-uid", {}),
    "tenant@example.com": ("provider-tenant-admin", {"role": "admin"}),
}


@pytest.fixture
def flow(tmp_path, monkeypatch):
    settings = auth.settings
    monkeypatch.setattr(settings, "env", "test")
    monkeypatch.setattr(settings, "allow_test_auth_bypass", False)
    monkeypatch.setattr(settings, "admin_emails", [ADMIN_EMAIL])
    monkeypatch.setenv("ALLOW_TEST_AUTH_BYPASS", "false")
    monkeypatch.setenv("SUPREMEAI_RUN_FABRIC_UNIVERSAL", "false")
    monkeypatch.setenv("ENABLE_DISASTER_RECOVERY_AGENT", "false")
    monkeypatch.setattr(_store, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(_store, "_DB_PATH", tmp_path / "tasks.sqlite")
    monkeypatch.setattr(security, "_IN_MEMORY_BLACKLIST", set())
    monkeypatch.setattr(security, "_ADMIN_REVOCATION_CACHE", collections.OrderedDict())
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(redis_manager, "_client", redis)
    monkeypatch.setattr(redis_manager, "_initialized", True)

    def sign_in(credentials):
        # বাংলা: কেবল external identity-provider transport বদল; app role/JWT/authdecision নয়।
        row = USERS.get(credentials["email"])
        if credentials["password"] != "fixture-password" or row is None:
            return SimpleNamespace(user=None)
        uid, metadata = row
        return SimpleNamespace(
            user=SimpleNamespace(
                id=uid, app_metadata=metadata, user_metadata={"role": "admin", "name": "Fixture"}
            )
        )

    provider = Mock(side_effect=sign_in)
    isolated_auth_client = SimpleNamespace(auth=SimpleNamespace(sign_in_with_password=provider))
    monkeypatch.setattr(
        auth,
        "db",
        SimpleNamespace(
            client=isolated_auth_client,
            create_auth_client=lambda: isolated_auth_client,
            close_auth_client=lambda client: None,
        ),
    )

    # বাংলা: task business store actual SQLite; observability DB-ও কেবল pytest temporary path।
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'observability.sqlite'}")
    sessions = async_sessionmaker(engine)

    @asynccontextmanager
    async def session_context():
        async with sessions() as session:
            yield session

    import core.database.session as db_session

    monkeypatch.setattr(db_session, "get_db_session_context", session_context)
    monkeypatch.setattr(orchestration.execution_recorder, "persist_execution", AsyncMock())
    from core.security import audit_logger

    monkeypatch.setattr(audit_logger, "log_security_event", AsyncMock())
    monkeypatch.setattr(orchestration, "_orchestrator", None)
    # বাংলা: production capability registration ও actual ToolPolicyGateway দুটোই চলবে।
    monkeypatch.setattr(orchestration, "tool_policy_gateway", ToolPolicyGateway())
    from core.llm.llm_gateway import llm_gateway

    llm = AsyncMock(return_value={"success": True, "text": "Fixture assistant response"})
    monkeypatch.setattr(llm_gateway, "acompletion", llm)

    app = FastAPI()
    app.include_router(auth.router, prefix="/api/v1")
    app.include_router(chat.router)
    app.include_router(admin.router)
    app.add_middleware(AuthMiddleware)
    # বাংলা: dependency_overrides ইচ্ছাকৃতভাবে খালি; issued token-ই sole identity source।
    assert app.dependency_overrides == {}
    with TestClient(app) as client:
        try:
            yield SimpleNamespace(client=client, provider=provider, llm=llm, redis=redis, app=app)
        finally:
            client.portal.call(engine.dispose)
            client.portal.call(redis.aclose)


def login(flow, email="alice@example.com"):
    response = flow.client.post(
        "/api/v1/auth/login", json={"username": email, "password": "fixture-password"}
    )
    assert response.status_code == 200
    return response.json()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_login_chat_task_ownership_and_session_logout(flow):
    session = login(flow)
    token = session["access_token"]
    me = flow.client.get("/api/v1/auth/me", headers=bearer(token))
    assert me.status_code == 200
    assert me.json()["user_id"] == "provider-alice"
    assert me.json()["role"] == "user"  # user_metadata.role=admin-এ বিশ্বাস নয়।
    # বাংলা: cookie-auth mutation-এ real CSRF check; spoofed body identity উপেক্ষিত।
    assert flow.client.post("/api/chat/orchestrate", json={"prompt": "hello"}).status_code == 403
    headers = {"X-CSRF-Token": flow.client.cookies.get(auth.CSRF_COOKIE_NAME)}
    completion = flow.client.post(
        "/api/chat/orchestrate", headers=headers, json={"prompt": "hello"}
    )
    assert completion.status_code == 200
    assert completion.json()["response"] == "Fixture assistant response"
    assert flow.llm.await_args.kwargs["context"].tenant_id == "provider-alice"
    submitted = flow.client.post(
        "/api/chat/orchestrate",
        headers=bearer(token),
        json={
            "prompt": "queue a task for this report",
            "tenant_id": "provider-bob",
            "user_id": "provider-bob",
        },
    )
    assert submitted.status_code == 200
    task_id = submitted.json()["response"]["task_id"]
    own = flow.client.get(f"/api/chat/tasks/{task_id}", headers=bearer(token))
    assert own.status_code == 200
    assert own.json()["task"]["created_by"] == "provider-alice"
    assert own.json()["task"]["tenant_id"] == "provider-alice"
    bob = login(flow, "bob@example.com")
    assert (
        flow.client.get(
            f"/api/chat/tasks/{task_id}", headers=bearer(bob["access_token"])
        ).status_code
        == 404
    )
    shared_tenant = auth.create_access_token(
        {"sub": "other-member", "tenant_id": "provider-alice", "role": "user"}
    )
    assert (
        flow.client.get(f"/api/chat/tasks/{task_id}", headers=bearer(shared_tenant)).status_code
        == 404
    )
    assert flow.client.post("/api/v1/auth/logout", headers=bearer(token)).status_code == 200
    assert flow.client.get("/api/v1/auth/me", headers=bearer(token)).status_code == 401
    assert flow.client.get(f"/api/chat/tasks/{task_id}", headers=bearer(token)).status_code == 401


@pytest.mark.parametrize(
    "email,expected", [(ADMIN_EMAIL, 503), ("tenant@example.com", 403), ("alice@example.com", 403)]
)
def test_real_login_to_global_admin_boundary(flow, email, expected):
    token = login(flow, email)["access_token"]
    response = flow.client.get(
        "/api/admin/infrastructure/disaster-recovery/backups", headers=bearer(token)
    )
    # বাংলা: configured platform admin পৌঁছাবে disabled-service guard-এ; অন্যদের আগে deny।
    assert response.status_code == expected
    if expected == 503:
        assert "disabled" in response.json()["detail"]


@pytest.mark.parametrize("mutation", ["signature", "aud", "iss", "expired", "refresh_type"])
def test_invalid_session_never_reaches_chat_or_admin(flow, mutation):
    session = login(flow)
    payload = jwt.decode(session["access_token"], options={"verify_signature": False})
    key = auth._get_secret_key()
    if mutation == "signature":
        key = "not-the-issuer-key-for-negative-fixture-only"
    if mutation in {"aud", "iss"}:
        payload[mutation] = "untrusted.example.invalid"
    if mutation == "expired":
        payload["exp"] = 1
    if mutation == "refresh_type":
        payload["type"] = "refresh"
    token = jwt.encode(payload, key, algorithm="HS256")
    # বাংলা: bad Bearer যেন valid cookie দিয়ে আড়াল না হয়।
    flow.client.cookies.clear()
    for path in [
        "/api/chat/capabilities",
        "/api/admin/infrastructure/disaster-recovery/backups",
        "/api/v1/auth/me",
    ]:
        assert flow.client.get(path, headers=bearer(token)).status_code == 401
    flow.llm.assert_not_awaited()


def test_refresh_rotates_repeatedly_but_replay_is_rejected(flow):
    original = login(flow)
    first = flow.client.post(
        "/api/v1/auth/refresh", json={"refresh_token": original["refresh_token"]}
    )
    assert first.status_code == 200
    second = flow.client.post(
        "/api/v1/auth/refresh", json={"refresh_token": first.json()["refresh_token"]}
    )
    assert second.status_code == 200
    assert (
        flow.client.get(
            "/api/v1/auth/me", headers=bearer(second.json()["access_token"])
        ).status_code
        == 200
    )
    replay = flow.client.post(
        "/api/v1/auth/refresh", json={"refresh_token": original["refresh_token"]}
    )
    assert replay.status_code == 401


def test_logout_revokes_refresh_cookie_too(flow):
    session = login(flow)
    assert (
        flow.client.post("/api/v1/auth/logout", headers=bearer(session["access_token"])).status_code
        == 200
    )
    assert (
        flow.client.post(
            "/api/v1/auth/refresh", json={"refresh_token": session["refresh_token"]}
        ).status_code
        == 401
    )
    assert auth.ACCESS_COOKIE_NAME not in flow.client.cookies
    assert auth.REFRESH_COOKIE_NAME not in flow.client.cookies


def test_bad_password_never_issues_session(flow):
    response = flow.client.post(
        "/api/v1/auth/login", json={"username": "alice@example.com", "password": "wrong"}
    )
    assert response.status_code == 401
    assert auth.ACCESS_COOKIE_NAME not in flow.client.cookies


def test_cookie_only_refresh_remains_supported(flow):
    login(flow)
    response = flow.client.post("/api/v1/auth/refresh", json={})
    assert response.status_code == 200
    assert flow.client.get("/api/v1/auth/me").status_code == 200


@pytest.mark.parametrize(
    "claims,expected",
    [
        ({"sub": "uid", "email": " PLATFORM@EXAMPLE.COM ", "role": "admin"}, 503),
        ({"sub": "platform@example.com", "role": "admin"}, 503),
        ({"sub": "uid", "email": ADMIN_EMAIL, "role": "user"}, 403),
        ({"sub": "uid", "email": [ADMIN_EMAIL], "role": "admin"}, 403),
        ({"sub": "uid", "email": {"email": ADMIN_EMAIL}, "role": "admin"}, 403),
        ({"sub": "uid", "email": None, "role": "admin"}, 403),
    ],
)
def test_signed_admin_identifiers_are_strict_and_role_guard_is_retained(flow, claims, expected):
    # বাংলা: issuer-signed malformed/legacy identity-ও actual HTTP guard দিয়েই যায়।
    token = auth.create_access_token(claims)
    assert (
        flow.client.get(
            "/api/admin/infrastructure/disaster-recovery/backups", headers=bearer(token)
        ).status_code
        == expected
    )


def test_provider_uid_allowlist_remains_supported(flow, monkeypatch):
    monkeypatch.setattr(dependencies.settings, "admin_emails", ["provider-tenant-admin"])
    token = login(flow, "tenant@example.com")["access_token"]
    assert (
        flow.client.get(
            "/api/admin/infrastructure/disaster-recovery/backups", headers=bearer(token)
        ).status_code
        == 503
    )


@pytest.mark.parametrize("outage", ["missing", "read", "consume", "revoke"])
def test_refresh_storage_outage_never_mints_session(flow, monkeypatch, outage):
    session = login(flow)
    if outage == "missing":
        monkeypatch.setattr(redis_manager, "_client", None)
    else:
        # বাংলা মন্তব্য: revoke_token এখন redis.set(..., ex=) ব্যবহার করে (setex deprecated); তাই একই write পথে outage ইনজেক্ট।
        method = {"read": "get", "consume": "set", "revoke": "set"}[outage]
        monkeypatch.setattr(
            flow.redis, method, AsyncMock(side_effect=ConnectionError("fixture storage outage"))
        )
    response = flow.client.post(
        "/api/v1/auth/refresh", json={"refresh_token": session["refresh_token"]}
    )
    assert response.status_code == 503
    assert "access_token" not in response.json()
    assert not response.headers.get_list("set-cookie")


def test_access_token_cannot_refresh_and_missing_token_cannot_authenticate(flow):
    session = login(flow)
    assert (
        flow.client.post(
            "/api/v1/auth/refresh", json={"refresh_token": session["access_token"]}
        ).status_code
        == 401
    )
    flow.client.cookies.clear()
    assert flow.client.post("/api/v1/auth/refresh", json={}).status_code == 401
    assert flow.client.get("/api/chat/capabilities").status_code == 401


def test_same_refresh_token_has_only_one_concurrent_winner(flow):
    import asyncio

    import httpx

    original = login(flow)

    async def race():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=flow.app), base_url="http://testserver"
        ) as client:
            return await asyncio.gather(
                *[
                    client.post(
                        "/api/v1/auth/refresh", json={"refresh_token": original["refresh_token"]}
                    )
                    for _ in range(2)
                ]
            )

    results = flow.client.portal.call(race)
    assert sorted(response.status_code for response in results) == [200, 401]
    winner = next(response.json() for response in results if response.status_code == 200)
    claims = jwt.decode(
        winner["access_token"],
        auth._get_secret_key(),
        algorithms=["HS256"],
        audience=auth.JWT_AUDIENCE,
        issuer=auth.JWT_ISSUER,
    )
    assert claims["sub"] == claims["tenant_id"] == "provider-alice"
    assert (
        claims["tfid"]
        == jwt.decode(original["refresh_token"], options={"verify_signature": False})["tfid"]
    )


def test_admin_login_read_refresh_and_logout_with_real_history_route(flow, monkeypatch):
    import json

    from core.agents.infrastructure.disaster_recovery_agent import disaster_recovery_agent

    # বাংলা: actual admin handler-এর শুধু Redis transport fake; DR/live backup চালানো নয়।
    monkeypatch.setenv("ENABLE_DISASTER_RECOVERY_AGENT", "true")
    history = [{"backup_id": "fixture_verified_backup", "status": "success"}]
    flow.client.portal.call(
        flow.redis.set, disaster_recovery_agent.backup_history_key, json.dumps(history)
    )
    session = login(flow, ADMIN_EMAIL)
    path = "/api/admin/infrastructure/disaster-recovery/backups"
    response = flow.client.get(path, headers=bearer(session["access_token"]))
    assert response.status_code == 200
    assert response.json() == {"status": "success", "total_backups": 1, "recent": history}
    rotated = flow.client.post("/api/v1/auth/refresh", json={})
    assert rotated.status_code == 200
    assert flow.client.get(path, headers=bearer(rotated.json()["access_token"])).status_code == 200
    assert (
        flow.client.post(
            "/api/v1/auth/logout", headers=bearer(rotated.json()["access_token"])
        ).status_code
        == 200
    )
    assert flow.client.get(path, headers=bearer(rotated.json()["access_token"])).status_code == 401
