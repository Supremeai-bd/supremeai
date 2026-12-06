from fastapi import HTTPException

from core.api.dependencies import get_tenant_db


def test_di():
    # Mocking JWT payload
    payload = {"sub": "test_tenant@supremeai.com", "role": "admin"}
    try:
        db = get_tenant_db(payload)
        print("✅ Success: TenantAwareFirestore initialized for:", db.tenant_id)
        assert db.tenant_id == "test_tenant@supremeai.com"
    except HTTPException as e:
        print("❌ Failed:", e.detail)


if __name__ == "__main__":
    test_di()


def _production_without_firestore(monkeypatch):
    """Mirror the production core image: not a test env, no google-cloud-firestore."""
    import core.database.tenant_db as tenant_db
    import core.services.storage.gcp_firestore as gcp_firestore
    import core.utils.environment as environment

    monkeypatch.setattr(environment, "is_test_environment", lambda: False)
    monkeypatch.setattr(tenant_db, "_HAS_FIRESTORE", False)
    monkeypatch.setattr(gcp_firestore, "get_firestore_client", lambda *a, **k: None)


def test_tenant_identity_needs_no_firestore_in_production(monkeypatch):
    """Live golden-eval root cause (2026-12-06): every get_tenant_db route 500'd in prod.

    /api/chat/get_completion only reads tenant_id/workspace_id, so building the
    dependency must not require a Firestore client.
    """
    _production_without_firestore(monkeypatch)
    db = get_tenant_db({"sub": "uid-1", "role": "user", "tenant_id": "uid-1"})
    assert db.tenant_id == "uid-1"
    assert db.workspace_id == "uid-1"


def test_firestore_use_without_sdk_still_fails_loudly(monkeypatch):
    """Lazy, not silent: a route that really touches Firestore gets the clear error."""
    import pytest

    _production_without_firestore(monkeypatch)
    db = get_tenant_db({"sub": "uid-1", "role": "user"})
    with pytest.raises(RuntimeError, match="Firestore client not available"):
        db.collection("conversations")
    with pytest.raises(RuntimeError, match="Firestore client not available"):
        _ = db.tenant_root
