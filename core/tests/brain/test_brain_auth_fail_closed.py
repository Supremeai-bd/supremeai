"""Regression tests for Tiny Brain fail-closed authentication."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from core.services.brain import main as brain_main


def test_verify_brain_token_fails_closed_in_production_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "")

    with pytest.raises(HTTPException) as exc_info:
        brain_main.verify_brain_token(None)
    assert exc_info.value.status_code == 503


def test_verify_brain_token_rejects_missing_or_wrong_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "expected-secret-token")

    with pytest.raises(HTTPException) as missing_exc:
        brain_main.verify_brain_token(None)
    assert missing_exc.value.status_code == 401

    with pytest.raises(HTTPException) as wrong_exc:
        brain_main.verify_brain_token("wrong-token")
    assert wrong_exc.value.status_code == 401

    assert brain_main.verify_brain_token("expected-secret-token") is True


def test_protected_route_rejects_unauthenticated_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "expected-secret-token")
    client = TestClient(brain_main.app)

    res = client.post("/v1/brain/route", json={"task": "hello"})
    assert res.status_code == 401

    ok_res = client.post(
        "/v1/brain/route",
        json={"task": "hello"},
        headers={"X-Brain-Token": "expected-secret-token"},
    )
    assert ok_res.status_code == 200
