"""Validation helpers for the Gateway-managed-key versus BYOK contract."""

from __future__ import annotations

import re

from fastapi import HTTPException

BYOK_UNSUPPORTED_DETAIL = (
    "BYOK provider credentials are not supported by the Gateway inference path. "
    "Create a Gateway-managed SupremeAI key instead."
)


def reject_unsupported_byok_input(body: dict) -> None:
    """Fail honestly instead of storing credentials that no inference path uses."""
    for field in ("secret", "rawSecret"):
        value = body.get(field)
        if value is None or value == "":
            continue
        if not isinstance(value, str):
            raise HTTPException(status_code=422, detail="Provider secret must be a string.")
        if value.strip():
            raise HTTPException(status_code=501, detail=BYOK_UNSUPPORTED_DETAIL)


def is_gateway_managed_key(record: dict) -> bool:
    """Only complete, server-issued SupremeAI key records are supported credentials."""
    record_id = str(record.get("id") or "")
    token_hash = record.get("token_hash")
    expires_at = record.get("expires_at")
    scopes = record.get("scopes")
    rate_limit = record.get("rateLimitRpm")
    return (
        str(record.get("provider") or "supremeai").strip().lower() == "supremeai"
        and re.fullmatch(r"k_[a-f0-9]{32}", record_id) is not None
        and isinstance(token_hash, str)
        and re.fullmatch(r"[a-f0-9]{64}", token_hash) is not None
        and isinstance(expires_at, (int, float))
        and not isinstance(expires_at, bool)
        and isinstance(scopes, list)
        and all(isinstance(scope, str) for scope in scopes)
        and type(rate_limit) is int
        and 1 <= rate_limit <= 60000
        and not record.get("secret_ciphertext")
    )
