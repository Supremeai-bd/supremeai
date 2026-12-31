"""Studio authentication routes (/auth/login, /auth/register, /auth/me, /auth/logout).

Moved out of ``gateway/service/app.py``; behaviour preserved, with the security
review fixes applied:
- per-IP and per-email login throttling (429 + Retry-After),
- passwords are never whitespace-stripped before hashing/verification,
- ``/auth/me`` returns the canonical account id (``usr-`` is not doubled) and
  resolves stored profile fields when available.

App-level helpers are read at call time via ``route_seam`` so monkeypatches on
``gateway.service.app`` keep reaching these routes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import urllib.parse
import urllib.request
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response

from . import storage as _storage
from . import user_store_security as _storage_security
from .auth_rate_limit import check_login_attempt
from .route_seam import seam as _seam

logger = logging.getLogger("supremeai.gateway")
router = APIRouter()

_ADMIN_PERMISSIONS = ["admin", "read", "write", "execute", "vault", "planner"]
_USER_PERMISSIONS = ["read", "write"]


async def _read_credentials_body(request: Request) -> dict:
    """Parse JSON (or form fallback) credential payload; 400 on malformed input."""
    try:
        body = await request.json()
    except Exception:
        try:
            form = await request.form()
            body = dict(form)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid JSON payload")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid request body")
    return body


def _verify_admin_password(password: str) -> bool:
    """Verify the configured admin password via admin_auth (plaintext or hash)."""
    try:
        from service.admin_auth import _verify_password
    except ImportError:
        try:
            from gateway.service.admin_auth import _verify_password
        except ImportError:
            _verify_password = None  # type: ignore[assignment]
    if _verify_password is not None:
        return _verify_password(password)
    import hmac

    env_pass = os.getenv("SUPREMEAI_ADMIN_PASSWORD", "").strip()
    return bool(env_pass) and hmac.compare_digest(password, env_pass)


def _admin_login_payload(request: Request, email: str, password: str, admin_email: Optional[str], authorized_admin_emails: set[str]):
    """Return the admin session payload when env admin credentials match, else None."""
    if not (admin_email or authorized_admin_emails):
        return None
    is_env_admin_match = bool(admin_email and email == admin_email and _verify_admin_password(password))
    is_whitelisted_admin = bool(email in authorized_admin_emails and _verify_admin_password(password))
    if not (is_env_admin_match or is_whitelisted_admin):
        return None
    token = _seam("_issue_signed_token")(client_name="studio-admin", quota="unlimited")
    return {
        "token": token,
        "access_token": token,
        "token_type": "bearer",
        "user_id": "usr-admin-primary",
        "role": "admin",
        "permissions": list(_ADMIN_PERMISSIONS),
        "user": {
            "id": "usr-admin-primary",
            "email": email or admin_email or "",
            "name": "SupremeAI Admin",
            "role": "admin",
        },
    }


def _registered_user_payload(email: str, password: str, authorized_admin_emails: set[str]):
    """Authenticate a durable users-table account; None when no match."""
    verify_user_password = _seam("verify_user_password")
    if verify_user_password is None:
        return None
    try:
        user = verify_user_password(email, password)
    except Exception as exc:
        logger.warning("Registered-user login storage failure (%s)", type(exc).__name__)
        user = None
    if not user:
        return None
    is_admin_user = (email in authorized_admin_emails) or (user.get("role") == "admin")
    client_name = "studio-admin" if is_admin_user else f"usr-{user['user_id']}"
    quota = "unlimited" if is_admin_user else "standard"
    role = "admin" if is_admin_user else user.get("role", "user")
    perms = list(_ADMIN_PERMISSIONS) if is_admin_user else list(_USER_PERMISSIONS)
    token = _seam("_issue_signed_token")(client_name=client_name, quota=quota)
    public_id = "usr-admin-primary" if is_admin_user else user["user_id"]
    return {
        "token": token,
        "access_token": token,
        "token_type": "bearer",
        "user_id": public_id,
        "role": role,
        "permissions": perms,
        "user": {
            "id": public_id,
            "email": user.get("email", email),
            "name": user.get("name", "") or ("SupremeAI Admin" if is_admin_user else ""),
            "role": role,
        },
    }


async def _supabase_login_payload(email: str, password: str, admin_email: Optional[str], authorized_admin_emails: set[str]):
    """Supabase Auth federated verification fallback; None when not available."""
    try:
        from core.database.supabase_client import db as _supa_db
    except ImportError:
        _supa_db = None
    if _supa_db is None:
        return None
    create_auth_client = getattr(_supa_db, "create_auth_client", None)
    if not callable(create_auth_client):
        return None
    auth_client = create_auth_client()
    if auth_client is None:
        return None
    try:
        res = await asyncio.to_thread(
            auth_client.auth.sign_in_with_password,
            {"email": email, "password": password},
        )
        if not (res and res.user):
            return None
        supa_uid = str(res.user.id)
        user_meta_role = (
            res.user.app_metadata.get("role")
            if hasattr(res.user, "app_metadata") and isinstance(res.user.app_metadata, dict)
            else None
        )
        is_admin = (email in authorized_admin_emails) or (email == admin_email) or (user_meta_role == "admin")
        role = "admin" if is_admin else (user_meta_role or "user")
        perms = list(_ADMIN_PERMISSIONS) if is_admin else list(_USER_PERMISSIONS)
        name = (
            (res.user.user_metadata.get("full_name") or res.user.user_metadata.get("name"))
            if hasattr(res.user, "user_metadata") and isinstance(res.user.user_metadata, dict)
            else None
        ) or (email.split("@")[0].capitalize() if "@" in email else "User")
        client_name = "studio-admin" if is_admin else f"usr-{supa_uid}"
        quota = "unlimited" if is_admin else "standard"
        token = _seam("_issue_signed_token")(client_name=client_name, quota=quota)
        public_id = "usr-admin-primary" if is_admin else supa_uid
        return {
            "token": token,
            "access_token": token,
            "token_type": "bearer",
            "user_id": public_id,
            "role": role,
            "permissions": perms,
            "user": {"id": public_id, "email": email, "name": name, "role": role},
        }
    except Exception as supa_err:
        logger.warning("Supabase login fallback check for %s: %s", email, type(supa_err).__name__)
        return None
    finally:
        close_auth_client = getattr(_supa_db, "close_auth_client", None)
        if callable(close_auth_client):
            close_auth_client(auth_client)


async def _verify_turnstile_if_enforced(body: dict, client_ip: str) -> None:
    """Verify Cloudflare Turnstile token on Gateway auth routes when enforced (Security S1).

    বাংলা মন্তব্য: Pages edge-এর পাশাপাশি সরাসরি Gateway (`api-ulw0.onrender.com`)
    কল করে captcha বাইপাস ঠেকাতে `TURNSTILE_ENFORCE_GATEWAY=1` + `TURNSTILE_SECRET_KEY`
    সেট থাকলে login/register-এ Turnstile টোকেন যাচাই বাধ্যতামূলক।
    """
    enforce = os.getenv("TURNSTILE_ENFORCE_GATEWAY", "").strip().lower() in {"1", "true", "yes"}
    secret = os.getenv("TURNSTILE_SECRET_KEY", "").strip()
    if not (enforce and secret):
        return
    token = str(body.get("turnstile_token") or body.get("cf-turnstile-response") or "").strip()
    if not token:
        raise HTTPException(status_code=403, detail="Captcha verification required")

    def _siteverify() -> bool:
        data = urllib.parse.urlencode({"secret": secret, "response": token, "remoteip": client_ip}).encode("utf-8")
        req = urllib.request.Request(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data=data,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        return bool(payload.get("success"))

    try:
        ok = await asyncio.to_thread(_siteverify)
    except Exception as exc:
        logger.warning("[auth] Turnstile siteverify failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Captcha verification service unavailable") from exc
    if not ok:
        raise HTTPException(status_code=403, detail="Captcha verification failed")


@router.post("/api/v1/auth/login")
@router.post("/api/auth/login")
@router.post("/auth/login")
async def studio_auth_login(request: Request):
    """Studio Admin/User login; returns a stateless signed session token."""
    body = await _read_credentials_body(request)
    email = str(body.get("email") or body.get("username") or "").strip().lower()
    # Passwords are compared byte-for-byte: never strip user input.
    password = str(body.get("password", ""))

    client_ip = _seam("_client_ip")(request)
    allowed, retry_after = check_login_attempt(client_ip, email)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Try again later.",
            headers={"Retry-After": str(int(retry_after) + 1)},
        )
    await _verify_turnstile_if_enforced(body, client_ip)

    admin_email = os.getenv("SUPREMEAI_ADMIN_LOGIN_EMAIL", "").strip().lower() or None
    authorized_admin_emails = _seam("_env_admin_emails")()

    payload = _admin_login_payload(request, email, password, admin_email, authorized_admin_emails)
    if payload is not None:
        return payload

    payload = _registered_user_payload(email, password, authorized_admin_emails)
    if payload is not None:
        return payload

    payload = await _supabase_login_payload(email, password, admin_email, authorized_admin_emails)
    if payload is not None:
        return payload

    raise HTTPException(status_code=401, detail="Invalid email or password")


@router.post("/api/v1/auth/register")
@router.post("/api/auth/register")
@router.post("/auth/register")
async def studio_auth_register(request: Request):
    """Persisted user registration (durable users table, signed session token)."""
    body = await _read_credentials_body(request)
    email = str(body.get("email") or body.get("username") or "").strip().lower()
    password = str(body.get("password", ""))
    name = str(body.get("name", "")).strip() or (email.split("@")[0].capitalize() if "@" in email else "User")

    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Valid email address is required")
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")

    # Rate-limit registration attempts per IP to curb email enumeration / abuse.
    allowed, retry_after = _seam("_guest_rate_limit")(request)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Registration rate limit exceeded. Retry after {int(retry_after)}s.",
            headers={"Retry-After": str(int(retry_after) + 1)},
        )
    await _verify_turnstile_if_enforced(body, _seam("_client_ip")(request))

    # Fail-closed preflight: never persist an account we cannot hand a signed
    # token to (otherwise a keygen outage leaves a row whose retry would 409).
    try:
        _seam("get_signing_secret")()
    except Exception as exc:  # keygen misconfiguration is surfaced as 503, never swallowed
        logger.error("[register] keygen unavailable: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="Token issuance is temporarily unavailable"
        ) from exc

    try:
        record = _seam("create_user")(email=email, password=password, name=name, role="user")
    except ValueError as exc:
        # বাংলা মন্তব্য: whitelist-বহির্ভূত বার্তা লগে যাবে, body-তে ফিক্সড fallback (issue #1840)।
        raise HTTPException(
            status_code=409,
            detail=_seam("_contract_detail")(exc, _seam("_REGISTER_CONFLICT_ALLOWED"), "Registration could not be completed"),
        ) from exc
    except Exception as exc:
        logger.warning("[register] persistence failed for %s: %s", email, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Registration is temporarily unavailable")

    require_email_verify = os.getenv("REQUIRE_EMAIL_VERIFICATION", "").strip().lower() in {"1", "true", "yes"}
    token = _seam("_issue_signed_token")(client_name=f"usr-{record['user_id']}", quota="standard")
    return {
        "token": token,
        "access_token": token,
        "token_type": "bearer",
        "user_id": record["user_id"],
        "role": record["role"],
        "permissions": list(_USER_PERMISSIONS),
        "email_verified": not require_email_verify,
        "verification_required": require_email_verify,
        "user": {
            "id": record["user_id"],
            "email": record["email"],
            "name": record["name"],
            "role": record["role"],
            "email_verified": not require_email_verify,
        },
    }


_LOCAL_CLIENT_RE = re.compile(r"usr-(usr-[a-f0-9]{12})")
_UUID_CLIENT_RE = re.compile(r"usr-([a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12})")


def _canonical_user_id(client: str) -> str:
    """Canonical account id for a keygen client label (never doubles ``usr-``).

    Login/register mint ``client = usr-<user_id>`` (e.g. ``usr-usr-<12hex>``);
    ``/auth/me`` must return the same ``usr-<12hex>`` the login response gave,
    matching ``auth_identity.resolve_user_id_from_token``'s unwrapping rules.
    """
    match = _LOCAL_CLIENT_RE.fullmatch(client)
    if match:
        return match[1]
    match = _UUID_CLIENT_RE.fullmatch(client)
    if match:
        return match[1].lower()
    if client.startswith("usr-"):
        return client
    return f"usr-{client}"


@router.get("/api/v1/auth/me")
@router.get("/v1/auth/me")
async def studio_auth_me(request: Request):
    """Validates session and returns current user profile."""
    auth_header = request.headers.get("authorization", "")
    token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else None
    if not token:
        raise HTTPException(status_code=401, detail="Missing bearer token")

    verify_key = _seam("verify_key")
    try:
        meta = verify_key(token)
    except Exception as exc:
        logger.debug("auth/me token verification failed (%s)", type(exc).__name__)
        meta = None
    if meta:
        client = str(meta.get("client") or "user")
        if client == "api-key":
            raise HTTPException(status_code=401, detail="API keys are not user sessions")
        quota = str(meta.get("quota") or "")
        authorized_admin_emails = _seam("_env_admin_emails")()

        is_admin_session = (
            client in {"studio-admin", "admin", "usr-admin-primary"}
            or quota == "unlimited"
            or client.lower() in authorized_admin_emails
        )
        if is_admin_session:
            admin_email = os.getenv("SUPREMEAI_ADMIN_LOGIN_EMAIL", "").strip().lower() or next(iter(sorted(authorized_admin_emails)), "")
            return {
                "authenticated": True,
                "user_id": "usr-admin-primary",
                "email": admin_email,
                "name": "SupremeAI Admin",
                "role": "admin",
                "permissions": list(_ADMIN_PERMISSIONS),
            }
        user_id = _canonical_user_id(client)
        user_email = ""
        user_name = ""
        get_user = getattr(_storage, "get_user_by_id", None)
        if get_user is not None:
            try:
                record = get_user(user_id)
            except Exception as exc:
                logger.warning("auth/me profile lookup failed (%s)", type(exc).__name__)
                record = None
            if record:
                user_email = str(record.get("email") or "")
                user_name = str(record.get("name") or "")
        if not user_name:
            user_name = user_id.removeprefix("usr-").capitalize() or "User"
        return {
            "authenticated": True,
            "user_id": user_id,
            "email": user_email,
            "name": user_name,
            "role": "user",
            "permissions": list(_USER_PERMISSIONS),
        }

    try:
        try:
            from gateway.service.admin_auth import verify_admin_jwt
        except ImportError:  # pragma: no cover - root-layout import fallback
            from service.admin_auth import verify_admin_jwt
        jwt_payload = verify_admin_jwt(token)
    except Exception as exc:  # HTTPException and verification faults alike → 401
        logger.debug("auth/me admin JWT rejected (%s)", type(exc).__name__)
        raise HTTPException(status_code=401, detail="Invalid or expired session token")

    role = str(jwt_payload.get("role") or "user")
    jwt_email = str(jwt_payload.get("email") or "")
    return {
        "authenticated": True,
        "user_id": str(jwt_payload.get("uid") or jwt_payload.get("sub") or "usr-admin-primary"),
        "email": jwt_email,
        "name": "SupremeAI Admin" if role == "admin" else (jwt_email.split("@")[0].capitalize() or "User"),
        "role": role,
        "permissions": list(_ADMIN_PERMISSIONS) if role == "admin" else list(_USER_PERMISSIONS),
    }


@router.post("/api/v1/auth/logout")
@router.post("/v1/auth/logout")
@router.post("/api/auth/logout")
@router.post("/auth/logout")
async def studio_auth_logout(request: Request, response: Response):
    """Revoke the persisted bearer session, then clear the trusted-browser cookie."""
    auth_header = request.headers.get("authorization", "")
    token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    if not token:
        raise HTTPException(status_code=401, detail="Missing bearer token")

    try:
        from .keygen import verify_key
    except ImportError:  # pragma: no cover - flat deploy layout
        from service.keygen import verify_key  # type: ignore[no-redef]
    claims = verify_key(token, check_server_state=False)
    client_name = str((claims or {}).get("client") or "")
    entropy = str((claims or {}).get("entropy") or "")
    if (
        not claims
        or not claims.get("exp")
        or not entropy
        or not (client_name in {"admin", "studio-admin", "usr-admin-primary"} or client_name.startswith("usr-"))
    ):
        raise HTTPException(status_code=401, detail="Invalid or expired session token")

    try:
        revoked = _storage_security.revoke_gateway_session(entropy, token)
    except _storage.UserStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail="Session store unavailable") from exc
    if not revoked:
        raise HTTPException(status_code=401, detail="Invalid or expired session token")

    response.delete_cookie("supreme_admin_trusted_browser", path="/")
    return {"status": "ok", "message": "Gateway bearer session revoked."}
