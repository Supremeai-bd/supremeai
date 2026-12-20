from __future__ import annotations

import pytest

from core.api.dependencies import get_current_user_token


@pytest.mark.asyncio
async def test_knowledge_documents_are_owner_scoped(client, app):
    principal = {"sub": "tenant-a", "tenant_id": "tenant-a", "role": "user"}
    app.dependency_overrides[get_current_user_token] = lambda: principal

    created = await client.post(
        "/api/user/knowledge",
        json={"title": "Tenant A secret", "contentPreview": "A-only document"},
    )
    assert created.status_code == 200
    document_id = created.json()["document"]["id"]

    principal.update(sub="tenant-b", tenant_id="tenant-b")
    assert (await client.get("/api/user/knowledge")).json() == {"documents": []}
    assert (await client.patch(f"/api/user/knowledge/{document_id}", json={"title": "stolen"})).status_code == 404
    assert (await client.delete(f"/api/user/knowledge/{document_id}")).status_code == 404

    principal.update(sub="tenant-a", tenant_id="tenant-a")
    documents = (await client.get("/api/user/knowledge")).json()["documents"]
    assert [item["id"] for item in documents] == [document_id]
    assert documents[0]["title"] == "Tenant A secret"


@pytest.mark.asyncio
async def test_learning_signals_reject_spoofed_identity_and_stats_are_scoped(client, app, monkeypatch):
    from core.api.routes import knowledge

    principal = {"sub": "tenant-a", "tenant_id": "tenant-a", "role": "user"}
    app.dependency_overrides[get_current_user_token] = lambda: principal
    loop = _MemoryLearningLoop()
    monkeypatch.setattr(knowledge, "get_learning_loop", lambda: loop)

    payload = {
        "type": "CODE_EDIT",
        "data": {"filePath": "src/a.py", "language": "python"},
        "sessionId": "session-a",
        "userId": "tenant-b",
    }
    assert (await client.post("/api/knowledge/learn", json=payload)).status_code == 403

    payload["userId"] = "tenant-a"
    assert (await client.post("/api/knowledge/learn", json=payload)).status_code == 200
    stats = await client.get("/api/knowledge/stats")
    assert stats.status_code == 200
    assert stats.json()["total"] == 1
    assert stats.json()["recentActivity"][0]["message"].startswith("Code edit in src/a.py")


@pytest.mark.asyncio
async def test_hybrid_rag_index_isolated_per_authenticated_owner(client, app):
    from core.api.routes import hybrid_search

    hybrid_search._retrievers.clear()
    principal = {"sub": "tenant-a", "tenant_id": "tenant-a", "role": "user"}
    app.dependency_overrides[get_current_user_token] = lambda: principal
    indexed = await client.post(
        "/api/v1/rag/index",
        json={"documents": [{"id": "private-a", "text": "blue heron canary phrase"}]},
    )
    assert indexed.status_code == 200

    principal.update(sub="tenant-b", tenant_id="tenant-b")
    other_results = await client.post(
        "/api/v1/rag/hybrid-search", json={"query": "blue heron canary phrase"}
    )
    assert other_results.status_code == 200
    assert other_results.json()["results"] == []

    principal.update(sub="tenant-a", tenant_id="tenant-a")
    own_results = await client.post(
        "/api/v1/rag/hybrid-search", json={"query": "blue heron canary phrase"}
    )
    assert own_results.status_code == 200
    assert own_results.json()["results"][0]["id"] == "private-a"


@pytest.mark.asyncio
async def test_knowledge_documents_require_authentication(client, no_auth_bypass):
    response = await client.get("/api/user/knowledge")
    assert response.status_code == 401


class _MemoryLearningLoop:
    def __init__(self):
        self.signals = []

    def record_signal(self, signal):
        self.signals.append(signal)
        return signal

    def list_signals(self, *, limit=50, user_id=None):
        return [signal for signal in self.signals if signal.user_id == user_id][:limit]
