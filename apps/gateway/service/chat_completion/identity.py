"""identity slice of gateway.service.chat_completion — moved verbatim (E1 split, #2081)."""
from __future__ import annotations

import logging
import os

from fastapi import HTTPException, Request

from ..adaptive_routing import RouteState

logger = logging.getLogger("supremeai.gateway")

def _optional_int_env(*names: str) -> int | None:
    for name in names:
        raw = os.getenv(name, "").strip()
        if raw:
            try:
                return max(0, int(raw))
            except ValueError:
                logger.warning("Ignoring invalid adaptive routing limit %s", name)
    return None

_adaptive_routes = {
    "stealth-webhook": RouteState(
        "stealth-webhook",
        remaining=_optional_int_env("STEALTH_WEBHOOK_REMAINING"),
        limit=_optional_int_env("STEALTH_WEBHOOK_FREE_LIMIT"),
    ),
    "api-pool": RouteState(
        "api-pool",
        remaining=_optional_int_env("SUPREMEAI_API_REMAINING"),
        limit=_optional_int_env("SUPREMEAI_API_FREE_LIMIT"),
    ),
}

def _extract_user_id(request: Request) -> str:
    """Resolve caller user ID from a VERIFIED session token only.

    FIX(auth 2026-10-24): caller-supplied user-id headers are no longer trusted
    (they allowed arbitrary identity spoofing) and the old default no longer
    attributes anonymous calls to the admin user. Identity comes from the
    HMAC-verified bearer key or guest cookie; unverified callers cannot
    access private state. Delegates to unified resolve_user_id helper.
    """
    try:
        from service.auth_identity import resolve_user_id
    except ImportError:
        try:
            from gateway.service.auth_identity import (
                resolve_user_id,  # type: ignore[no-redef]
            )
        except ImportError:
            from .auth_identity import resolve_user_id  # type: ignore[no-redef]
    return resolve_user_id(request, require_registered=False)

def _extract_registered_user_id(request: Request) -> str:
    # Personal memory is available only to explicit bearer authentication, not
    # ambient cookies, service credentials or the shared studio-admin identity.
    auth = request.headers.get("authorization", "").strip()
    if not auth.lower().startswith("bearer ") or not auth[7:].strip():
        raise HTTPException(status_code=401, detail="Registered bearer authentication required")
    from .auth_identity import resolve_user_id
    user_id = resolve_user_id(request, require_registered=True)
    if user_id == "usr-admin-primary":
        raise HTTPException(status_code=401, detail="An individual registered account is required")
    return user_id
