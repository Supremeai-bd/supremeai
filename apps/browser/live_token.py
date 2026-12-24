"""
browser/live_token.py — signed short-lived WebSocket tokens for the Live
Remote Browser (#1997).

Pattern source: ``gateway/service/keygen.py`` (HMAC-SHA256, full 64-hex
signature, embedded ``.exp`` claim, fail-closed on missing vault secret,
``hmac.compare_digest`` for constant-time comparison). The live token uses a
distinct ``lv1.`` prefix and ``rsplit``-based parsing so it can never be
confused with (or accepted as) an ``sk-supreme-`` API key, and a session id
containing dots survives round-trip parsing (maxsplit).

Format:  ``lv1.{session_id}.{exp_unix}.{sig64}``
Signed:   HMAC-SHA256(secret, "lv1.{session_id}.{exp}")   (full hex digest)

Security contract (#1997):
* verify BEFORE ``websocket.accept()`` — an unauthenticated client never
  completes the handshake;
* missing vault secret ⇒ every verification fails closed (returns None);
* expired token ⇒ fail closed;
* token is bound to ONE session_id (a leaked token cannot open another
  session's stream).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
import logging

logger = logging.getLogger(__name__)

__all__ = [
    "LIVE_TOKEN_PREFIX",
    "DEFAULT_TTL_SECONDS",
    "issue_live_token",
    "verify_live_token",
    "get_signing_secret",
]

LIVE_TOKEN_PREFIX = "lv1."  # nosec B105 - token version prefix constant, not a credential value
DEFAULT_TTL_SECONDS = 300  # spec: signed short-lived token (5 minutes)


_SECRET_ENV_KEYS = ("SUPREMEAI_MASTER_KEY", "API_KEY_SIGNING_SECRET", "JWT_SECRET")


def get_signing_secret() -> str:
    """Vault secret shared with the token issuer (fail-closed)."""
    for env_key in _SECRET_ENV_KEYS:
        val = os.getenv(env_key)
        if val:
            return val
    raise RuntimeError(
        "CRITICAL: live-browser signing secret missing "
        f"({', '.join(_SECRET_ENV_KEYS)}). Fail-closed."
    )


def issue_live_token(
    session_id: str,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    *,
    now: int | None = None,
    secret: str | None = None,
) -> str:
    """Mint ``lv1.{session_id}.{exp}.{sig}`` for one session.

    ``secret``/``now`` exist for tests and for the TS issuer's parity tests;
    production callers use the vault secret and the wall clock.
    """
    if not session_id or not isinstance(session_id, str):
        raise ValueError("session_id is required to issue a live token")
    ttl = int(ttl_seconds)
    if ttl <= 0:
        raise ValueError("ttl_seconds must be positive")
    key = secret if secret is not None else get_signing_secret()
    base_time = int(time.time()) if now is None else int(now)
    exp = base_time + ttl
    payload = f"{LIVE_TOKEN_PREFIX}{session_id}.{exp}"
    sig = hmac.new(key.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_live_token(
    token: str | None,
    session_id: str,
    *,
    now: int | None = None,
    secret: str | None = None,
) -> bool:
    """True only for a well-formed, unexpired token bound to ``session_id``.

    Never raises: any malformed input, missing secret, bad signature or
    expired claim fails closed (False).
    """
    if not token or not isinstance(token, str) or not session_id:
        return False
    if not token.startswith(LIVE_TOKEN_PREFIX):
        return False

    payload_and_sig = token[len(LIVE_TOKEN_PREFIX) :]
    payload, sep, provided_sig = payload_and_sig.rpartition(".")
    if not sep or len(provided_sig) != 64:
        return False
    # payload = "{session_id}.{exp}" — session ids may contain dots, so the
    # LAST dot is the exp claim boundary and everything before it is the id.
    session_and_exp = f"{LIVE_TOKEN_PREFIX}{payload}"
    bound_session, dot, exp_claim = session_and_exp.rpartition(".")
    if not dot or not bound_session.startswith(LIVE_TOKEN_PREFIX):
        return False
    bound_session = bound_session[len(LIVE_TOKEN_PREFIX) :]
    if bound_session != session_id:
        return False
    try:
        exp = int(exp_claim)
    except (TypeError, ValueError) as exc:
        logger.debug("live_token: token coercion failed, fail-closed")
        return False

    try:
        key = secret if secret is not None else get_signing_secret()
    except RuntimeError as exc:
        logger.debug("live_token: vault unavailable, fail-closed")
        return False  # no vault secret ⇒ fail closed, never open

    # Recompute over the exact payload bytes as issued (key first, keygen parity).
    expected = hmac.new(key.encode(), session_and_exp.encode(), hashlib.sha256).hexdigest()
    if not (len(provided_sig) == len(expected) and hmac.compare_digest(provided_sig, expected)):
        return False

    base = int(time.time()) if now is None else int(now)
    return exp > base
