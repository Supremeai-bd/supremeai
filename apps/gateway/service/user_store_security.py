"""Managed-key/session persistence and storage-path security for Gateway SQLite."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import tempfile
import time
from typing import Any, Dict

logger = logging.getLogger("supremeai.gateway.storage")


def _storage_backend():
    """Resolve storage lazily to avoid a storage ↔ policy import cycle."""
    try:
        from . import storage as backend
    except ImportError:
        try:
            from gateway.service import storage as backend
        except ImportError:
            import storage as backend  # type: ignore[no-redef]
    return backend


def _is_production_storage_env() -> bool:
    """Share one production-mode check across every Gateway SQLite store."""
    return any(
        os.getenv(name, "").strip().lower() in {"production", "prod", "staging"}
        for name in ("ENV", "ENVIRONMENT", "SUPREMEAI_ENV", "APP_ENV")
    )


def _assert_production_storage_path(
    path: str, *, explicitly_configured: bool | None = None
) -> None:
    """Fail closed unless production SQLite uses an explicitly provisioned path."""
    if not _is_production_storage_env():
        return
    if explicitly_configured is None:
        explicitly_configured = bool(
            os.getenv("SUPREMEAI_DB_PATH", "").strip()
            or os.getenv("SUPREMEAI_DATA_DIR", "").strip()
        )
    if not explicitly_configured:
        raise RuntimeError(
            "Production Gateway SQLite requires an operator-provisioned durable path; "
            "configure SUPREMEAI_DB_PATH or SUPREMEAI_DATA_DIR."
        )

    resolved = os.path.realpath(path)
    temporary_roots = {
        os.path.realpath(tempfile.gettempdir()),
        os.path.realpath("/tmp"),
        os.path.realpath("/var/tmp"),
        os.path.realpath("/dev/shm"),
    }
    for temp_root in temporary_roots:
        try:
            is_temporary = os.path.commonpath((temp_root, resolved)) == temp_root
        except ValueError:
            is_temporary = False
        if is_temporary:
            raise RuntimeError(
                "Production Gateway SQLite cannot use ephemeral temporary storage; "
                "provision durable storage and configure its path explicitly."
            )


def update_user_store_record(
    table_name: str, user_id: str, record_id: str, data: Dict[str, Any]
) -> Dict[str, Any] | None:
    """Replace one owned record; return None only when the owner/id pair is absent."""
    backend = _storage_backend()
    backend._check_user_store_table(table_name)
    payload = dict(data)
    payload["id"] = record_id
    payload.setdefault("updated_at", time.time())
    with backend._user_store_db() as conn:
        cursor = conn.execute(
            f"UPDATE {table_name} SET data_json = ?, updated_at = ? WHERE user_id = ? AND id = ?",
            (json.dumps(payload), payload["updated_at"], user_id, record_id),
        )
        return payload if cursor.rowcount == 1 else None


def _digest_hex(raw_value: str) -> str:
    """Return SHA-256 hex digest for high-entropy server-issued tokens."""
    return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()


def api_key_auth_record(entropy: str, token: str) -> Dict[str, Any] | None:
    """Return active Gateway-key metadata only after owner, hash, and expiry checks."""
    if not isinstance(entropy, str) or not re.fullmatch(r"[a-f0-9]{32}", entropy):
        return None
    token_hash = _digest_hex(token)
    record_id = f"k_{entropy}"
    backend = _storage_backend()
    with backend._user_store_db() as conn:
        row = conn.execute(
            "SELECT user_id, data_json FROM user_api_keys WHERE id = ?", (record_id,)
        ).fetchone()
    if row is None:
        return None
    record = backend._decode_user_store_record(row["data_json"])
    if record.get("status") != "active":
        return None
    stored_hash = record.get("token_hash")
    if not isinstance(stored_hash, str) or not hmac.compare_digest(stored_hash, token_hash):
        return None
    expires_at = record.get("expires_at")
    try:
        if not isinstance(expires_at, (int, float)) or float(expires_at) <= time.time():
            return None
    except (TypeError, ValueError):
        return None
    scopes = record.get("scopes")
    rate_limit_rpm = record.get("rateLimitRpm", record.get("rate_limit_rpm", 120))
    if (
        not isinstance(scopes, list)
        or not all(isinstance(scope, str) for scope in scopes)
        or type(rate_limit_rpm) is not int
        or not 1 <= rate_limit_rpm <= 60_000
    ):
        return None
    # #2596 E2: a minted key may carry a catalog key_type (unified / vision /
    # task-* / train). Pass it through when present and well-formed so the
    # serving path can enforce the type's model set (honest deny); anything
    # else stays untyped — old records keep today's behaviour unchanged.
    key_type = record.get("key_type")
    if key_type is not None and (
        not isinstance(key_type, str)
        or not key_type.strip()
        or key_type.strip() != key_type
    ):
        return None
    return {
        "id": record_id,
        "user_id": str(row["user_id"]),
        "scopes": list(scopes),
        "expires_at": float(expires_at),
        "rate_limit_rpm": rate_limit_rpm,
        "key_type": key_type,
    }


def consume_api_key_request(key_id: str, rate_limit_rpm: int, now: float | None = None) -> bool:
    """Atomically enforce one fixed 60-second request window per managed key."""
    if (
        not isinstance(key_id, str)
        or not re.fullmatch(r"k_[a-f0-9]{32}", key_id)
        or type(rate_limit_rpm) is not int
        or not 1 <= rate_limit_rpm <= 60_000
    ):
        return False
    now = time.time() if now is None else float(now)
    backend = _storage_backend()
    with backend._user_store_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT window_started_at, request_count FROM api_key_rate_limits WHERE key_id = ?",
            (key_id,),
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO api_key_rate_limits (key_id, window_started_at, request_count) VALUES (?, ?, 1)",
                (key_id, now),
            )
            return True
        window_started_at = float(row["window_started_at"])
        request_count = int(row["request_count"])
        if now - window_started_at >= 60 or now < window_started_at:
            conn.execute(
                "UPDATE api_key_rate_limits SET window_started_at = ?, request_count = 1 WHERE key_id = ?",
                (now, key_id),
            )
            return True
        if request_count >= rate_limit_rpm:
            return False
        conn.execute(
            "UPDATE api_key_rate_limits SET request_count = request_count + 1 WHERE key_id = ?",
            (key_id,),
        )
        return True


def register_gateway_session(
    session_id: str, token: str, user_id: str, expires_at: float
) -> None:
    """Persist a newly issued bearer session before the token is returned."""
    if not re.fullmatch(r"[a-f0-9]{32}", session_id) or not user_id:
        raise ValueError("Invalid Gateway session claims")
    token_hash = _digest_hex(token)
    backend = _storage_backend()
    with backend._user_store_db() as conn:
        conn.execute(
            "INSERT INTO gateway_sessions (session_id, token_hash, user_id, expires_at, revoked_at) "
            "VALUES (?, ?, ?, ?, NULL)",
            (session_id, token_hash, user_id, float(expires_at)),
        )


def gateway_session_is_active(session_id: str, token: str) -> bool:
    """Verify a session record against the exact bearer and its absolute expiry."""
    token_hash = _digest_hex(token)
    backend = _storage_backend()
    with backend._user_store_db() as conn:
        row = conn.execute(
            "SELECT token_hash, expires_at, revoked_at FROM gateway_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    if row is None or row["revoked_at"] is not None or float(row["expires_at"]) <= time.time():
        return False
    return hmac.compare_digest(str(row["token_hash"]), token_hash)


def revoke_gateway_session(session_id: str, token: str) -> bool:
    """Revoke one exact session; missing/foreign rows are not acknowledged as revoked."""
    token_hash = _digest_hex(token)
    backend = _storage_backend()
    with backend._user_store_db() as conn:
        cursor = conn.execute(
            "UPDATE gateway_sessions SET revoked_at = ? "
            "WHERE session_id = ? AND token_hash = ? AND revoked_at IS NULL",
            (time.time(), session_id, token_hash),
        )
        if cursor.rowcount == 1:
            return True
        row = conn.execute(
            "SELECT token_hash, revoked_at FROM gateway_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        return bool(
            row
            and row["revoked_at"] is not None
            and hmac.compare_digest(str(row["token_hash"]), token_hash)
        )


def _credential_fernet_keys():
    """Resolve rotating Fernet keys; never invent an encryption key or store plaintext."""
    backend = _storage_backend()
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:  # pragma: no cover - locked Gateway dependency
        raise backend.UserStoreUnavailable("Credential encryption unavailable") from exc
    raw = (
        os.getenv("ENCRYPTION_KEYS")
        or os.getenv("ENCRYPTION_KEY")
        or os.getenv("SUPREMEAI_CREDENTIAL_ENC_KEY")
        or ""
    )
    values = [value.strip() for value in raw.split(",") if value.strip()]
    if not values:
        raise backend.UserStoreUnavailable("Credential encryption unavailable")
    result = []
    for value in values:
        try:
            result.append(Fernet(value.encode("ascii")))
        except (ValueError, UnicodeEncodeError):
            derived = base64.urlsafe_b64encode(
                hashlib.sha256(value.encode("utf-8")).digest()
            )
            result.append(Fernet(derived))
    return result


def encrypt_user_secret(secret: str) -> str:
    """Encrypt a provider credential at rest; encryption failure is fail-closed."""
    if not isinstance(secret, str) or not secret:
        raise ValueError("Credential secret is required")
    backend = _storage_backend()
    try:
        return "fernet:v1:" + _credential_fernet_keys()[0].encrypt(secret.encode("utf-8")).decode("ascii")
    except backend.UserStoreUnavailable:
        raise
    except Exception as exc:
        logger.error("API credential encryption failed (%s)", type(exc).__name__)
        raise backend.UserStoreUnavailable("Credential encryption unavailable") from exc


def decrypt_user_secret(ciphertext: str) -> str:
    """Decrypt an encrypted provider credential for the trusted server-side use path."""
    backend = _storage_backend()
    if not isinstance(ciphertext, str) or not ciphertext.startswith("fernet:v1:"):
        raise backend.UserStoreUnavailable("Credential ciphertext is invalid")
    token = ciphertext.removeprefix("fernet:v1:").encode("ascii")
    last_error = None
    for fernet in _credential_fernet_keys():
        try:
            return fernet.decrypt(token).decode("utf-8")
        except Exception as exc:
            last_error = exc
    raise backend.UserStoreUnavailable("Credential decryption unavailable") from last_error
