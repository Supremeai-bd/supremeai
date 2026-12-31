"""Security S1 & S3 unit tests for Gateway auth_routes (Turnstile + email verification)."""
from __future__ import annotations

import io
import json
import urllib.request

import pytest
from fastapi import HTTPException

from apps.gateway.service import auth_routes


@pytest.mark.asyncio
async def test_turnstile_skipped_when_not_enforced(monkeypatch):
    monkeypatch.delenv("TURNSTILE_ENFORCE_GATEWAY", raising=False)
    monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)
    await auth_routes._verify_turnstile_if_enforced({}, "127.0.0.1")


@pytest.mark.asyncio
async def test_turnstile_rejects_missing_token_when_enforced(monkeypatch):
    monkeypatch.setenv("TURNSTILE_ENFORCE_GATEWAY", "1")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "test-secret")
    with pytest.raises(HTTPException) as exc:
        await auth_routes._verify_turnstile_if_enforced({}, "127.0.0.1")
    assert exc.value.status_code == 403
    assert "Captcha" in exc.value.detail


@pytest.mark.asyncio
async def test_turnstile_accepts_valid_token(monkeypatch):
    monkeypatch.setenv("TURNSTILE_ENFORCE_GATEWAY", "1")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "test-secret")

    class _FakeResp(io.BytesIO):
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=8: _FakeResp(json.dumps({"success": True}).encode("utf-8")),
    )
    await auth_routes._verify_turnstile_if_enforced({"turnstile_token": "ok-tok"}, "127.0.0.1")


@pytest.mark.asyncio
async def test_turnstile_rejects_invalid_token(monkeypatch):
    monkeypatch.setenv("TURNSTILE_ENFORCE_GATEWAY", "1")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "test-secret")

    class _FakeResp(io.BytesIO):
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=8: _FakeResp(json.dumps({"success": False}).encode("utf-8")),
    )
    with pytest.raises(HTTPException) as exc:
        await auth_routes._verify_turnstile_if_enforced({"turnstile_token": "bad-tok"}, "127.0.0.1")
    assert exc.value.status_code == 403
