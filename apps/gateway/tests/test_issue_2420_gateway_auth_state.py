from __future__ import annotations

import hashlib

import pytest
from fastapi import HTTPException, Request, Response

try:
    from service import auth_identity, auth_verification, storage, user_store_security
    from service.auth_routes import studio_auth_logout
    from service.compat.workspace import _require_knowledge_uid
    from service.keygen import generate_key, verify_key
except ImportError:  # pragma: no cover - repository-root import layout
    from gateway.service import (
        auth_identity,
        auth_verification,
        storage,
        user_store_security,
    )
    from gateway.service.auth_routes import studio_auth_logout
    from gateway.service.compat.workspace import _require_knowledge_uid
    from gateway.service.keygen import generate_key, verify_key


@pytest.fixture
def gateway_store(monkeypatch, tmp_path):
    monkeypatch.setenv("ENV", "test")
    monkeypatch.setenv("ENVIRONMENT", "test")
    # বাংলা মন্তব্য: legacy guest bypass সক্রিয় থাকলেও managed-key scope/owner/RPM enforce হতে হবে।
    monkeypatch.setenv("SUPREMEAI_TEST_GUEST_BYPASS", "1")
    monkeypatch.setenv("SUPREMEAI_MASTER_KEY", "issue-2420-offline-signing-secret")
    monkeypatch.setattr(storage, "_DB_PATH", str(tmp_path / "issue-2420-gateway.sqlite"))
    monkeypatch.setattr(storage, "_USE_MEM_FALLBACK", False)
    storage._INITIALIZED_PATHS.discard(storage._DB_PATH)
    storage.init_db()
    return storage


def _request(method: str, path: str, token: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [(b"authorization", f"Bearer {token}".encode())],
            "query_string": b"",
            "scheme": "https",
            "server": ("gateway.test", 443),
            "client": ("127.0.0.1", 12345),
        }
    )


def _managed_key(
    store, *, scopes: list[str], user_id: str = "usr-owner", rate_limit_rpm: int = 60
) -> str:
    token = generate_key("api-key", "standard", ttl_seconds=60 * 60)
    claims = verify_key(token, check_server_state=False)
    assert claims
    key_id = f"k_{claims['entropy']}"
    store.save_user_store_record(
        "user_api_keys",
        user_id,
        key_id,
        {
            "id": key_id,
            "status": "active",
            "token_hash": hashlib.sha256(token.encode()).hexdigest(),
            "expires_at": float(claims["exp"]),
            "scopes": scopes,
            "rateLimitRpm": rate_limit_rpm,
        },
    )
    return token


def test_managed_api_key_scope_is_method_and_path_limited(gateway_store):
    token = _managed_key(gateway_store, scopes=["knowledge:read"])

    read_request = _request("GET", "/api/user/knowledge/doc-1", token)
    assert auth_verification._required_api_key_scope(read_request) == "knowledge:read"
    assert _require_knowledge_uid(read_request) == "usr-owner"
    assert read_request.state.api_key_auth["user_id"] == "usr-owner"

    write_request = _request("POST", "/api/user/knowledge", token)
    assert auth_verification._required_api_key_scope(write_request) is None
    with pytest.raises(HTTPException):
        _require_knowledge_uid(write_request)

    unrelated_request = _request("GET", "/api/admin/users", token)
    assert auth_verification._required_api_key_scope(unrelated_request) is None
    with pytest.raises(HTTPException) as identity_error:
        auth_identity.resolve_user_id_from_token(token, require_registered=False)
    assert identity_error.value.status_code == 401


def test_managed_api_key_rate_limit_is_enforced(gateway_store):
    token = _managed_key(
        gateway_store, scopes=["chat:write"], rate_limit_rpm=1
    )
    first = _request("POST", "/v1/chat/completions", token)
    assert auth_verification._verify_client_auth(first, token) is True

    second = _request("POST", "/v1/chat/completions", token)
    with pytest.raises(HTTPException) as error:
        auth_verification._verify_client_auth(second, token)
    assert error.value.status_code == 429
    assert error.value.headers["Retry-After"] == "60"


@pytest.mark.asyncio
async def test_account_session_is_persisted_and_logout_revokes_it(gateway_store):
    token = auth_verification._issue_signed_token("usr-usr-a1b2c3d4e5f6", "standard")
    claims = verify_key(token)
    assert claims and claims["exp"]
    assert user_store_security.gateway_session_is_active(claims["entropy"], token)

    response = Response()
    result = await studio_auth_logout(
        _request("POST", "/auth/logout", token), response
    )
    assert result["status"] == "ok"
    assert not user_store_security.gateway_session_is_active(claims["entropy"], token)
    assert verify_key(token) is None
    assert "supreme_admin_trusted_browser" in response.headers.get("set-cookie", "")


@pytest.mark.asyncio
async def test_logout_rejects_unknown_or_expired_session(gateway_store):
    token = generate_key("usr-usr-a1b2c3d4e5f6", "standard", ttl_seconds=60)
    response = Response()
    with pytest.raises(HTTPException) as error:
        await studio_auth_logout(
            _request("POST", "/auth/logout", token), response
        )
    assert error.value.status_code == 401
