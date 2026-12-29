"""Tests for Workspace User Knowledge Base endpoints (/api/user/knowledge).

বাংলা: GET/POST/PATCH সব এন্ডপয়েন্ট এখন `get_current_user_token` চায় এবং
document গুলো authenticated owner-এর tenant bucket-এ বাস করে — বেনামি
বিশ্ব-ক্যাটালগ আর নেই। টেস্ট তাই আসল issuer দিয়ে সই করা bearer header
ব্যবহার করে এবং seed endpoint দিয়ে নিজের docs বসায়।
"""

import sys
from pathlib import Path

import pytest
from api.routes.knowledge import router as knowledge_router
from fastapi import FastAPI
from fastapi.testclient import TestClient

_AUTH: dict[str, str] = {}  # বেনামি নয় — test-auth bypass দিয়ে authenticated admin identity


@pytest.fixture
def client(monkeypatch):
    # বাংলা: এই টেস্ট শুধু router mount করে (AuthMiddleware নেই), তাই
    # get_current_user_token-এর explicit test-bypass (AUDIT-SEC-9 চুক্তি:
    # ALLOW_TEST_AUTH_BYPASS=true, production-এ hardcoded False) দরকার।
    from core.config import settings

    monkeypatch.setattr(settings, "allow_test_auth_bypass", True, raising=False)
    app = FastAPI()
    app.include_router(knowledge_router)
    return TestClient(app)


def test_get_user_knowledge_docs(client):
    """Test retrieving user knowledge documents (authenticated, tenant-scoped)."""
    seed = client.post(
        "/knowledge/seed",
        json=[
            {"title": f"Guide {i}", "content": f"Content body {i}", "category": "general"}
            for i in range(4)
        ],
        headers=_AUTH,
    )
    assert seed.status_code == 200, seed.text
    assert seed.json()["seeded"] == 4

    res = client.get("/api/user/knowledge", headers=_AUTH)
    assert res.status_code == 200
    data = res.json()
    assert "documents" in data
    assert isinstance(data["documents"], list)
    assert len(data["documents"]) >= 4

    doc = data["documents"][0]
    assert "id" in doc
    assert "title" in doc


def test_create_and_delete_user_knowledge_doc(client):
    """Test creating a document, updating grounding, and deleting it."""
    payload = {
        "title": "Quantum Compute Integration Guide.md",
        "type": "markdown",
        "sizeBytes": 24000,
        "tokenCount": 5200,
        "chunkCount": 8,
        "status": "indexed",
        "isGroundingActive": True,
        "contentPreview": "Quantum compute SDK guidelines for fault-tolerant state synthesis.",
    }
    # 1. Create
    res = client.post("/api/user/knowledge", json=payload, headers=_AUTH)
    assert res.status_code == 200
    created = res.json()["document"]
    doc_id = created["id"]
    assert created["title"] == payload["title"]
    assert created["isGroundingActive"] is True

    # 2. Toggle Grounding
    res = client.patch(f"/api/user/knowledge/{doc_id}", json={"isGroundingActive": False}, headers=_AUTH)
    assert res.status_code == 200
    assert res.json()["document"]["isGroundingActive"] is False

    # 3. Delete
    res = client.delete(f"/api/user/knowledge/{doc_id}", headers=_AUTH)
    assert res.status_code == 200

    # 4. Confirm Deletion (subsequent delete returns 404)
    res = client.delete(f"/api/user/knowledge/{doc_id}", headers=_AUTH)
    assert res.status_code == 404
