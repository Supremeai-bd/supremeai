"""Auth endpoints (A1–A7) — standalone ecosystem (#2078 D1 split)..

বাংলা: সাতটি auth রুট; অ্যাপ এখানে নয় — composition root সব include করে।
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ecosystem.standalone_deps import (
    _ALLOW_SIGNUP,
    _dump,
    _extract_bearer,
    _require_admin,
    _require_user,
)
from ecosystem.standalone_models import (
    LoginRequest,
    RegisterRequest,
    RoleUpdateRequest,
)
from ecosystem.users import (
    User,
    UserExistsError,
    UserNotFoundError,
    get_session_store,
    get_user_store,
)

router = APIRouter()

# ===========================================================================
#  AUTH ENDPOINTS  (A1–A7)  — 7 endpoints
# ===========================================================================


@router.post("/api/v1/auth/register", status_code=201, tags=["auth"])
def auth_register(req: RegisterRequest) -> dict[str, Any]:
    """A1 — register a new user. First user becomes admin. Returns ``{user, token}``."""
    if not _ALLOW_SIGNUP:
        raise HTTPException(403, "signup disabled (ECOSYSTEM_ALLOW_SIGNUP=false)")
    store = get_user_store()
    try:
        user = store.register(req.email, req.password, req.name)
    except UserExistsError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    store.touch_last_login(user.user_id)
    token, sess = get_session_store().issue(user)
    return {"user": _dump(user), "token": token, "session_id": sess.session_id}


@router.post("/api/v1/auth/login", tags=["auth"])
def auth_login(req: LoginRequest) -> dict[str, Any]:
    """A2 — email + password login. Returns ``{user, token}``."""
    store = get_user_store()
    user = store.authenticate(req.email, req.password)
    if user is None:
        raise HTTPException(401, "invalid email or password")
    store.touch_last_login(user.user_id)
    token, sess = get_session_store().issue(user)
    return {"user": _dump(user), "token": token, "session_id": sess.session_id}


@router.get("/api/v1/auth/me", tags=["auth"])
def auth_me(user: User = Depends(_require_user)) -> dict[str, Any]:
    """A3 — return the current user profile."""
    return _dump(user)  # type: ignore[return-value]


@router.post("/api/v1/auth/logout", tags=["auth"])
def auth_logout(user: User = Depends(_require_user), request: Request = None) -> dict[str, Any]:
    """A4 — invalidate the current session."""
    tok = _extract_bearer(request.headers.get("Authorization"))  # type: ignore[union-attr]
    if tok:
        get_session_store().revoke_by_token(tok)
    return {"ok": True}


@router.post("/api/v1/auth/refresh", tags=["auth"])
def auth_refresh(user: User = Depends(_require_user), request: Request = None) -> dict[str, Any]:
    """A7 — rotate the current session and return a fresh token."""
    tok = _extract_bearer(request.headers.get("Authorization"))  # type: ignore[union-attr]
    if not tok:
        raise HTTPException(401, "missing token")
    refreshed = get_session_store().refresh(tok)
    if refreshed is None:
        raise HTTPException(401, "session not refreshable")
    new_token, _sess = refreshed
    return {"token": new_token}


@router.get("/api/v1/auth/users", tags=["auth"])
def auth_list_users(_: User = Depends(_require_admin)) -> list[dict[str, Any]]:
    """A5 — list all users (admin only)."""
    return [_dump(u) for u in get_user_store().list_users()]  # type: ignore[list-item]


@router.patch("/api/v1/auth/users/{user_id}/role", tags=["auth"])
def auth_set_role(
    user_id: str, req: RoleUpdateRequest, _: User = Depends(_require_admin)
) -> dict[str, Any]:
    """A6 — promote/demote a user (admin only)."""
    try:
        user = get_user_store().set_role(user_id, req.role)
    except UserNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _dump(user)  # type: ignore[return-value]
