"""The registered swarm endpoint delegates through the resilience adapter.

বাংলা (#2163): identity কেবল JWT principal থেকে; body-র user_id প্রত্যাখ্যাত;
session_id orchestrator-এ যায় ও owner-এ বাঁধা; gateway `user_id=` kwarg
tenant-aware InferenceContext হয়ে CostGuard-এ পৌঁছায়।
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.api.routes import agent_tasks


@pytest.fixture()
def calls(monkeypatch):
    recorded: list[dict] = []

    class FakeSwarmAdapter:
        async def execute_task(self, prompt: str, user_id: str, session_id: str | None = None):
            recorded.append({"prompt": prompt, "user_id": user_id, "session_id": session_id})
            workspace = SimpleNamespace(
                test_results={"passed": True, "feedback": "verified"},
                work_product={"generated_code": "print('ok')"},
                errors=[],
            )
            return SimpleNamespace(
                status="completed", task_id="task-123", workspace=workspace, errors=[]
            )

    monkeypatch.setattr(agent_tasks, "ZeroCostSwarmOrchestrator", FakeSwarmAdapter)
    monkeypatch.setattr(agent_tasks, "_session_owners", type(agent_tasks._session_owners)())
    return recorded


def _client(sub: str | None = "test-user") -> TestClient:
    app = FastAPI()
    app.include_router(agent_tasks.router)
    principal = {"sub": sub} if sub is not None else {}
    app.dependency_overrides[agent_tasks.get_current_user_token] = lambda: principal
    return TestClient(app)


def test_registered_swarm_route_uses_resilience_adapter(calls):
    response = _client().post("/api/v1/agents/swarm/execute", json={"task": "run safely"})

    assert response.status_code == 200, response.text
    assert len(calls) == 1
    assert calls[0]["prompt"] == "run safely"
    assert calls[0]["user_id"] == "test-user"  # JWT sub, never the body
    assert response.json()["status"] == "completed"
    assert response.json()["results"]["passed_qa"] is True


@pytest.mark.parametrize("field", ["user_id", "tenant_id"])
def test_caller_supplied_identity_is_rejected(calls, field):
    response = _client().post(
        "/api/v1/agents/swarm/execute", json={"task": "run safely", field: "victim"}
    )
    assert response.status_code == 422
    assert calls == []


def test_missing_subject_is_unauthorized(calls):
    response = _client(sub=None).post("/api/v1/agents/swarm/execute", json={"task": "x"})
    assert response.status_code == 401
    assert calls == []


def test_session_id_reaches_orchestrator_scoped_to_owner(calls):
    response = _client("alice").post(
        "/api/v1/agents/swarm/execute", json={"task": "t", "session_id": "s-1"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["session_id"] == "s-1"
    key = calls[0]["session_id"]
    assert key.endswith(":s-1") and key != "s-1"


def test_session_owned_by_another_principal_is_forbidden(calls):
    assert _client("alice").post(
        "/api/v1/agents/swarm/execute", json={"task": "t", "session_id": "shared"}
    ).status_code == 200
    stolen = _client("mallory").post(
        "/api/v1/agents/swarm/execute", json={"task": "t", "session_id": "shared"}
    )
    assert stolen.status_code == 403
    assert len(calls) == 1  # mallory-র কাজ কখনো চলেনি
    # মালিক নিজে আবার একই session ব্যবহার করতে পারে
    assert _client("alice").post(
        "/api/v1/agents/swarm/execute", json={"task": "t2", "session_id": "shared"}
    ).status_code == 200


# --- AC(2): gateway `user_id=` → tenant-aware InferenceContext → CostGuard ---------


class _BudgetExceeded(RuntimeError):
    pass


def _gateway_with_guard(monkeypatch, seen: list[tuple[str, float]]):
    from core.llm.llm_gateway import completion as completion_mod
    from core.llm.llm_gateway import llm_gateway

    class FakeCostGuard:
        def __init__(self, _db):
            pass

        async def check_budget(self, tenant_id, estimated_cost):
            seen.append((tenant_id, estimated_cost))
            raise _BudgetExceeded(f"budget exceeded for {tenant_id}")

    monkeypatch.setattr(completion_mod, "get_firestore_db", lambda *a, **k: object())
    monkeypatch.setattr(completion_mod, "CostGuard", FakeCostGuard)
    monkeypatch.setattr(type(llm_gateway), "_ensure_litellm_ready", lambda self: None)
    return llm_gateway


def test_gateway_user_id_kwarg_binds_cost_guard_tenant(monkeypatch):
    seen: list[tuple[str, float]] = []
    gateway = _gateway_with_guard(monkeypatch, seen)
    with pytest.raises(_BudgetExceeded):
        asyncio.run(
            gateway.acompletion(
                model="m", messages=[{"role": "user", "content": "hi"}], user_id="alice"
            )
        )
    assert [t for t, _ in seen] == ["alice"]


def test_gateway_placeholder_user_id_is_not_billed_to_a_fake_tenant():
    from core.llm.llm_gateway.context import context_from_legacy_user_id

    ctx = context_from_legacy_user_id("default_user_session", None, None, "general", False, None)
    assert ctx is not None and ctx.tenant_id == "anonymous"
    explicit = context_from_legacy_user_id("alice", None, "tenant-x", "general", False, None)
    assert explicit is None  # caller-এর নিজের tenant_id প্রাধান্য পায়
