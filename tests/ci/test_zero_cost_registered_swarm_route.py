"""The registered swarm endpoint delegates through the resilience adapter."""
from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.api.routes import agent_tasks


def test_registered_swarm_route_uses_resilience_adapter(monkeypatch):
    calls: list[tuple[str, str]] = []

    class FakeSwarmAdapter:
        async def execute_task(self, prompt: str, user_id: str):
            calls.append((prompt, user_id))
            workspace = SimpleNamespace(
                test_results={"passed": True, "feedback": "verified"},
                work_product={"generated_code": "print('ok')"},
                errors=[],
            )
            return SimpleNamespace(
                status="completed",
                task_id="task-123",
                workspace=workspace,
                errors=[],
            )

    monkeypatch.setattr(agent_tasks, "ZeroCostSwarmOrchestrator", FakeSwarmAdapter)
    app = FastAPI()
    app.include_router(agent_tasks.router)
    app.dependency_overrides[agent_tasks.get_current_user_token] = lambda: {
        "sub": "test-user"
    }

    response = TestClient(app).post(
        "/api/v1/agents/swarm/execute",
        json={"task": "run safely", "user_id": "user-7"},
    )

    assert response.status_code == 200, response.text
    assert calls == [("run safely", "user-7")]
    assert response.json()["status"] == "completed"
    assert response.json()["results"]["passed_qa"] is True
