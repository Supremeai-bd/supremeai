"""Mounted Gateway API-key contract tests for issue #2476.

All requests use the local FastAPI app and a temporary SQLite store. The only
successful inference request is the deterministic greeting fast path; no live
provider, Edge worker, production key, or upstream target is contacted.
"""

from __future__ import annotations

import hashlib
import json
import sys

import pytest
from fastapi.testclient import TestClient

from gateway.service import storage
from gateway.service.app import app as gateway_app
from gateway.service.keygen import generate_key


@pytest.fixture()
def gateway_client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENV", "test")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("SUPREMEAI_TEST_GUEST_BYPASS", "0")
    monkeypatch.setenv("SUPREMEAI_MASTER_KEY", "issue-2476-local-signing-and-encryption-key")
    monkeypatch.setenv("API_KEY_SIGNING_SECRET", "issue-2476-local-signing-and-encryption-key")
    monkeypatch.setenv("SUPREMEAI_TRIVIAL_FASTPATH", "1")

    db_path = str(tmp_path / "issue-2476-gateway.sqlite")
    # Pytest can import the deploy tree as either `service.*` or
    # `gateway.service.*`; both module identities must target the same fixture DB.
    storage_modules = {id(storage): storage}
    for module_name in ("service.storage", "gateway.service.storage"):
        module = sys.modules.get(module_name)
        if module is not None and hasattr(module, "_INITIALIZED_PATHS"):
            storage_modules[id(module)] = module
    for store_module in storage_modules.values():
        monkeypatch.setattr(store_module, "_DB_PATH", db_path)
        monkeypatch.setattr(store_module, "_USE_MEM_FALLBACK", False)
        store_module._INITIALIZED_PATHS.discard(db_path)
        store_module.init_db()

    admin_token = generate_key("studio-admin")
    # Do not enter TestClient's lifespan context: that startup path hydrates
    # deployment secrets and launches background health/catalog loops.
    client = TestClient(gateway_app, raise_server_exceptions=False)
    yield client, {"Authorization": f"Bearer {admin_token}"}, storage


def _create_key(client: TestClient, headers: dict[str, str], name: str, scopes: list[str]):
    response = client.post(
        "/api/api-keys/create",
        headers=headers,
        json={"name": name, "provider": "supremeai", "scopes": scopes},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body.get("key"), dict)
    assert isinstance(body.get("secret"), str) and body["secret"]
    return body


def test_mounted_managed_key_lifecycle_auth_scope_probe_revoke_and_delete(gateway_client):
    client, session_headers, store = gateway_client

    created = _create_key(client, session_headers, "lifecycle-chat", ["chat:write"])
    public_dto = created["key"]
    token = created["secret"]
    key_id = public_dto["id"]
    assert token.startswith("sk-supreme-api-key.standard.")
    assert public_dto["provider"] == "supremeai"
    assert public_dto["status"] == "active"
    assert "secret" not in public_dto
    assert "token_hash" not in public_dto

    stored = store.get_user_store_record("user_api_keys", "usr-admin-primary", key_id)
    assert stored is not None
    assert stored["token_hash"] == hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert token not in json.dumps(stored)
    assert "secret_ciphertext" not in stored

    listed = client.get("/api/api-keys", headers=session_headers)
    assert listed.status_code == 200
    listed_body = listed.json()
    listed_key = next(item for item in listed_body["keys"] if item["id"] == key_id)
    assert listed_key["secretMasked"] != token
    assert "secret" not in listed_key
    assert "token_hash" not in listed_key
    assert token not in json.dumps(listed_body)

    # Mounted OpenAI-compatible inference accepts the exact server-issued token.
    used = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {token}"},
        json={"messages": [{"role": "user", "content": "hi"}]},
    )
    assert used.status_code == 200, used.text
    assert used.json()["choices"][0]["message"]["content"]

    # Scope denial is exercised through the mounted chat route, not only a helper.
    read_only = _create_key(client, session_headers, "lifecycle-read-only", ["models:read"])
    denied = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {read_only['secret']}"},
        json={"messages": [{"role": "user", "content": "hi"}]},
    )
    assert denied.status_code == 401

    probe = client.post(f"/api/api-keys/{key_id}/probe", headers=session_headers, json={})
    assert probe.status_code == 501
    assert "probing is unsupported" in probe.json()["detail"].lower()

    revoked = client.post(f"/api/api-keys/{key_id}/revoke", headers=session_headers, json={})
    assert revoked.status_code == 200
    assert revoked.json()["key"]["status"] == "revoked"

    rejected = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {token}"},
        json={"messages": [{"role": "user", "content": "hi"}]},
    )
    assert rejected.status_code == 401

    deleted = client.delete(f"/api/api-keys/{key_id}", headers=session_headers)
    assert deleted.status_code == 200
    assert deleted.json() == {"success": True, "deletedId": key_id}
    remaining = client.get("/api/api-keys", headers=session_headers)
    assert all(item["id"] != key_id for item in remaining.json()["keys"])


def test_unauthenticated_key_management_is_denied(gateway_client):
    client, _session_headers, _store = gateway_client

    assert client.get("/api/api-keys").status_code == 401
    assert client.post("/api/api-keys/create", json={"name": "anonymous"}).status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "openai-byok", "provider": "openai"},
        {"name": "supremeai-browser-secret", "provider": "supremeai", "secret": "provider-secret-value"},
        {"name": "supremeai-raw-secret", "provider": "supremeai", "rawSecret": "provider-secret-value"},
    ],
)
def test_create_rejects_byok_without_persisting_active_credential(gateway_client, payload):
    client, session_headers, store = gateway_client

    response = client.post("/api/api-keys/create", headers=session_headers, json=payload)

    assert response.status_code == 501
    assert "BYOK" in response.json()["detail"]
    assert store.list_user_store("user_api_keys", "usr-admin-primary") == []


def test_legacy_byok_rows_are_unsupported_and_only_removable(gateway_client):
    client, session_headers, store = gateway_client
    for key_id, provider in (("legacy-openai", "openai"), ("legacy-supremeai-byok", "supremeai")):
        store.save_user_store_record(
            "user_api_keys",
            "usr-admin-primary",
            key_id,
            {
                "id": key_id,
                "name": "Legacy BYOK",
                "provider": provider,
                "secretMasked": "sk-••••••••cret",
                "secret_ciphertext": "fernet:v1:offline-legacy-ciphertext-fixture",
                "status": "active",
                "rateLimitRpm": 120,
                "scopes": ["chat:write"],
                "createdAt": "2026-12-15T00:00:00Z",
                **(
                    {"expires_at": 1, "healthStatus": "healthy"}
                    if key_id == "legacy-openai"
                    else {}
                ),
            },
        )

    listed = client.get("/api/api-keys", headers=session_headers)
    assert listed.status_code == 200
    listed_by_id = {row["id"]: row for row in listed.json()["keys"]}
    assert listed_by_id["legacy-openai"]["status"] == "unsupported"
    assert listed_by_id["legacy-openai"]["healthStatus"] == "untested"
    assert listed_by_id["legacy-supremeai-byok"]["status"] == "unsupported"
    assert "offline-legacy-ciphertext-fixture" not in listed.text
    assert "secret_ciphertext" not in listed.text

    update = client.patch(
        "/api/api-keys/legacy-supremeai-byok",
        headers=session_headers,
        json={"name": "edited legacy key"},
    )
    assert update.status_code == 409
    assert "unsupported" in update.json()["detail"].lower()

    raw_secret_update = client.patch(
        "/api/api-keys/legacy-supremeai-byok",
        headers=session_headers,
        json={"secret": "another-provider-secret"},
    )
    assert raw_secret_update.status_code == 501
    unchanged = store.get_user_store_record(
        "user_api_keys", "usr-admin-primary", "legacy-supremeai-byok"
    )
    assert unchanged["name"] == "Legacy BYOK"

    revoke = client.post(
        "/api/api-keys/legacy-supremeai-byok/revoke",
        headers=session_headers,
        json={},
    )
    assert revoke.status_code == 409
    assert "unsupported" in revoke.json()["detail"].lower()
    unchanged = store.get_user_store_record(
        "user_api_keys", "usr-admin-primary", "legacy-supremeai-byok"
    )
    assert unchanged["status"] == "active"

    removed = client.delete("/api/api-keys/legacy-openai", headers=session_headers)
    assert removed.status_code == 200
    assert removed.json()["deletedId"] == "legacy-openai"
    assert store.get_user_store_record("user_api_keys", "usr-admin-primary", "legacy-openai") is None
