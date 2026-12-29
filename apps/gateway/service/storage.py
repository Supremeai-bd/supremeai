"""
service/storage.py — SQLite persistence for SupremeAI Gateway.

Legacy stores may use an in-memory fallback; private user-store CRUD requires SQLite.

Provides persistent storage for:
1. Conversation-ID & Session carry-over with message history persistence.
2. User preferences (hidden tool cards, pinned tools, dashboard layout, theme).
3. Thread-safe execution with automated schema migrations.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

logger = logging.getLogger("supremeai.gateway.storage")

import tempfile

try:
    from .storage_security import (
        _assert_production_storage_path,
        _is_production_storage_env,
    )
except ImportError:  # pragma: no cover - flat deploy layout
    try:
        from gateway.service.storage_security import (
            _assert_production_storage_path,
            _is_production_storage_env,
        )
    except ImportError:
        from storage_security import (  # noqa: F401 - re-exported for preference_store
            _assert_production_storage_path,
            _is_production_storage_env,
        )

try:
    from .password_hashing import hash_password as _scrypt_hash
    from .password_hashing import needs_rehash, verify_password
except ImportError:  # pragma: no cover - flat deploy layout
    try:
        from gateway.service.password_hashing import hash_password as _scrypt_hash
        from gateway.service.password_hashing import needs_rehash, verify_password
    except ImportError:
        from service.password_hashing import hash_password as _scrypt_hash
        from service.password_hashing import needs_rehash, verify_password

_DATA_DIR = os.getenv("SUPREMEAI_DATA_DIR", "").strip() or os.path.join(tempfile.gettempdir(), "supremeai_data")

# Resolved at import from the environment only; directory creation and schema
# initialization are lazy (first connection / explicit init_db) so importing
# this module has no filesystem side effects.
_DB_PATH = os.getenv("SUPREMEAI_DB_PATH", os.path.join(_DATA_DIR, "gateway_state.db")).strip()
_INITIALIZED_PATHS: set[str] = set()
_INIT_LOCK = threading.RLock()

_MEM_FALLBACK: Dict[str, Any] = {
    "conversations": {},
    "messages": {},
    "preferences": {},
    "trusted_browsers": {},
    "users": {},
    "guest_tokens": {},
    "user_knowledge": {},
    "user_webhooks": {},
    "user_api_keys": {},
    "user_projects": {},
    "app_settings": {},
}
_USE_MEM_FALLBACK = False
_CONVERSATION_LOCK = threading.RLock()


def _connect_raw(path: str):
    """Open a SQLite connection (creating the parent directory lazily)."""
    _assert_production_storage_path(path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


@contextmanager
def get_db():
    """Provides a SQLite connection with WAL mode and row factory.

    The tables are created lazily on first use of each database path, so
    importing this module never touches the filesystem.
    """
    _assert_production_storage_path(_DB_PATH)
    if _USE_MEM_FALLBACK:
        yield None
        return

    _ensure_schema_for(_DB_PATH)
    conn = None
    try:
        conn = _connect_raw(_DB_PATH)
    except Exception as exc:
        logger.warning("SQLite connection unavailable (%s); fallback depends on caller", type(exc).__name__)
        if conn is not None:
            try:
                conn.close()
            except Exception as close_exc:
                logger.debug("SQLite close failed (%s)", type(close_exc).__name__)
        yield None
        return

    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception as rb_exc:
            logger.debug("SQLite rollback failed (%s)", type(rb_exc).__name__)
        raise
    finally:
        try:
            conn.close()
        except Exception as cl_exc:
            logger.debug("SQLite close failed (%s)", type(cl_exc).__name__)


_SCHEMA_STATEMENTS = (
    "CREATE TABLE IF NOT EXISTS conversations ( id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL, metadata_json TEXT );",
    "CREATE TABLE IF NOT EXISTS messages ( id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at REAL NOT NULL, extra_json TEXT, FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE );",
    "CREATE TABLE IF NOT EXISTS user_preferences ( user_id TEXT PRIMARY KEY, preferences_json TEXT NOT NULL, updated_at REAL NOT NULL );",
    "CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id);",
    "CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id);",
    "CREATE TABLE IF NOT EXISTS trusted_browsers ( token_hash TEXT PRIMARY KEY, browser_id TEXT UNIQUE NOT NULL, uid TEXT NOT NULL, email TEXT NOT NULL, user_agent TEXT, created_at REAL NOT NULL, expires_at REAL NOT NULL, last_used_at REAL, revoked INTEGER NOT NULL DEFAULT 0 );",
    "CREATE INDEX IF NOT EXISTS idx_tb_expires ON trusted_browsers(expires_at);",
    "CREATE INDEX IF NOT EXISTS idx_tb_uid ON trusted_browsers(uid);",
    "CREATE TABLE IF NOT EXISTS user_passkeys ( credential_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user', public_key_spki TEXT NOT NULL, counter INTEGER NOT NULL DEFAULT 0, device_name TEXT NOT NULL, created_at REAL NOT NULL, last_used_at REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0 );",
    "CREATE INDEX IF NOT EXISTS idx_passkeys_user ON user_passkeys(user_id);",
    "CREATE INDEX IF NOT EXISTS idx_passkeys_role ON user_passkeys(role);",
    "CREATE TABLE IF NOT EXISTS users ( user_id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, name TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT 'user', verified INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL );",
    "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);",
    "CREATE TABLE IF NOT EXISTS guest_tokens ( token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0 );",
    "CREATE INDEX IF NOT EXISTS idx_guest_tokens_expires ON guest_tokens(expires_at);",
    "CREATE TABLE IF NOT EXISTS user_knowledge ( id TEXT PRIMARY KEY, user_id TEXT NOT NULL, data_json TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL );",
    "CREATE INDEX IF NOT EXISTS idx_uk_user ON user_knowledge(user_id);",
    "CREATE TABLE IF NOT EXISTS user_webhooks ( id TEXT PRIMARY KEY, user_id TEXT NOT NULL, data_json TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL );",
    "CREATE INDEX IF NOT EXISTS idx_uw_user ON user_webhooks(user_id);",
    "CREATE TABLE IF NOT EXISTS user_api_keys ( id TEXT PRIMARY KEY, user_id TEXT NOT NULL, data_json TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL );",
    "CREATE INDEX IF NOT EXISTS idx_uak_user ON user_api_keys(user_id);",
    "CREATE TABLE IF NOT EXISTS api_key_rate_limits ( key_id TEXT PRIMARY KEY, window_started_at REAL NOT NULL, request_count INTEGER NOT NULL );",
    "CREATE TABLE IF NOT EXISTS gateway_sessions ( session_id TEXT PRIMARY KEY, token_hash TEXT NOT NULL, user_id TEXT NOT NULL, expires_at REAL NOT NULL, revoked_at REAL );",
    "CREATE INDEX IF NOT EXISTS idx_gateway_sessions_user ON gateway_sessions(user_id);",
    "CREATE TABLE IF NOT EXISTS user_projects ( id TEXT PRIMARY KEY, user_id TEXT NOT NULL, data_json TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL );",
    "CREATE INDEX IF NOT EXISTS idx_up_user ON user_projects(user_id);",
    "CREATE TABLE IF NOT EXISTS app_settings ( key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at REAL NOT NULL );",
)


def _create_schema(conn) -> None:
    """Execute every DDL statement on an open SQLite connection."""
    for statement in _SCHEMA_STATEMENTS:
        conn.execute(statement)


def _ensure_schema_for(path: str) -> None:
    """Create the SQLite schema once per database path (lazy init)."""
    _assert_production_storage_path(path)
    if path in _INITIALIZED_PATHS:
        return
    with _INIT_LOCK:
        if path in _INITIALIZED_PATHS:
            return
        conn = None
        try:
            conn = _connect_raw(path)
            _create_schema(conn)
            conn.commit()
            _INITIALIZED_PATHS.add(path)
            logger.info("Gateway SQLite storage initialized at %s", path)
        except Exception as exc:
            logger.warning("SQLite schema initialization failed (%s); fallback depends on caller", type(exc).__name__)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception as close_exc:
                    logger.debug("SQLite close failed (%s)", type(close_exc).__name__)


def init_db() -> None:
    """Initialize database tables for conversations, messages, and user preferences."""
    global _USE_MEM_FALLBACK
    path = _DB_PATH
    _assert_production_storage_path(path)
    conn = None
    try:
        conn = _connect_raw(path)
        _create_schema(conn)
        conn.commit()
        _INITIALIZED_PATHS.add(path)
        logger.info("Gateway SQLite storage initialized at %s", path)
    except Exception as exc:
        logger.warning("Failed to initialize SQLite storage: %s. Using memory fallback.", type(exc).__name__)
        _USE_MEM_FALLBACK = True
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as close_exc:
                logger.debug("SQLite close failed (%s)", type(close_exc).__name__)


# ── Conversation & Message Persistence ───────────────────────────────────────

@contextmanager
def _conversation_db():
    # Process-local fallback cannot establish cross-worker ownership or durable
    # history. Private conversation operations must report storage failure.
    with get_db() as conn:
        if conn is None:
            raise RuntimeError("Conversation storage unavailable")
        yield conn


def save_conversation(
    conv_id: str,
    user_id: str = "usr-admin-primary",
    title: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Creates or updates a conversation record."""
    if not user_id:
        raise PermissionError("Conversation owner is required")
    now = time.time()
    clean_title = (title or "New Conversation").strip()[:120]
    meta_str = json.dumps(metadata or {})

    with _CONVERSATION_LOCK, _conversation_db() as conn:
        result = conn.execute(
            """
            INSERT INTO conversations (id, user_id, title, created_at, updated_at, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = COALESCE(?, conversations.title),
                updated_at = excluded.updated_at,
                metadata_json = COALESCE(?, conversations.metadata_json)
            WHERE conversations.user_id = excluded.user_id;
            """,
            (conv_id, user_id, clean_title, now, now, meta_str,
             clean_title if title is not None else None,
             json.dumps(metadata) if metadata is not None else None),
        )
        if result.rowcount != 1:
            raise PermissionError("Conversation access denied")
        stored_title = conn.execute("SELECT title FROM conversations WHERE id = ?", (conv_id,)).fetchone()["title"]

    return {
        "id": conv_id,
        "user_id": user_id,
        "title": stored_title,
        "updated_at": now,
    }


def add_message(
    conversation_id: str,
    role: str,
    content: str,
    msg_id: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
    user_id: str = "usr-admin-primary",
) -> Dict[str, Any]:
    """Appends a message to a conversation, updating the conversation's timestamp."""
    mid = msg_id or f"msg-{uuid.uuid4().hex[:12]}"
    now = time.time()
    extra_str = json.dumps(extra or {})

    if not user_id:
        raise PermissionError("Conversation owner is required")
    # The owner check, optional creation and message insertion are one write
    # transaction, so another process cannot replace the owner between them.
    with _CONVERSATION_LOCK, _conversation_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        title = content[:40] if role == "user" else "New Conversation"
        result = conn.execute(
            """INSERT INTO conversations (id, user_id, title, created_at, updated_at, metadata_json)
               VALUES (?, ?, ?, ?, ?, '{}')
               ON CONFLICT(id) DO UPDATE SET updated_at = excluded.updated_at
               WHERE conversations.user_id = excluded.user_id""",
            (conversation_id, user_id, title, now, now),
        )
        if result.rowcount != 1:
            raise PermissionError("Conversation access denied")
        conn.execute(
            """
            INSERT INTO messages (id, conversation_id, role, content, created_at, extra_json)
            VALUES (?, ?, ?, ?, ?, ?);
            """,
            (mid, conversation_id, role, content, now, extra_str),
        )

    return {
        "id": mid,
        "conversation_id": conversation_id,
        "role": role,
        "content": content,
        "created_at": now,
        "extra": extra or {},
    }


def get_conversation(conversation_id: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Returns conversation metadata along with ordered message history."""
    with _CONVERSATION_LOCK, _conversation_db() as conn:
        query = "SELECT * FROM conversations WHERE id = ?"
        params: List[Any] = [conversation_id]
        if user_id:
            query += " AND user_id = ?"
            params.append(user_id)
        conv_row = conn.execute(query, params).fetchone()
        if not conv_row:
            return None

        msg_rows = conn.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC;",
            (conversation_id,),
        ).fetchall()

        messages = [
            {
                "id": m["id"],
                "role": m["role"],
                "content": m["content"],
                "created_at": m["created_at"],
                "extra": json.loads(m["extra_json"] or "{}"),
            }
            for m in msg_rows
        ]

        return {
            "id": conv_row["id"],
            "user_id": conv_row["user_id"],
            "title": conv_row["title"],
            "created_at": conv_row["created_at"],
            "updated_at": conv_row["updated_at"],
            "metadata": json.loads(conv_row["metadata_json"] or "{}"),
            "messages": messages,
            "message_count": len(messages),
        }


def list_conversations(user_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    """Returns summary list of recent conversations ordered by updated_at descending."""
    with _CONVERSATION_LOCK, _conversation_db() as conn:
        query = "SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) as msg_count FROM conversations c"
        params: List[Any] = []
        if user_id:
            query += " WHERE c.user_id = ?"
            params.append(user_id)
        query += " ORDER BY c.updated_at DESC LIMIT ?;"
        params.append(limit)

        rows = conn.execute(query, params).fetchall()
        return [
            {
                "id": r["id"],
                "user_id": r["user_id"],
                "title": r["title"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "message_count": r["msg_count"],
            }
            for r in rows
        ]


def delete_conversation(conversation_id: str, user_id: Optional[str] = None) -> bool:
    """Deletes conversation and associated messages."""
    with _CONVERSATION_LOCK, _conversation_db() as conn:
        query = "DELETE FROM conversations WHERE id = ?"
        params: List[Any] = [conversation_id]
        if user_id:
            query += " AND user_id = ?"
            params.append(user_id)
        cur = conn.execute(query, params)
        if cur.rowcount > 0:
            conn.execute("DELETE FROM messages WHERE conversation_id = ?;", (conversation_id,))
            return True
        return False


# ── Trusted Browser (7-day admin remember) Persistence ─────────────────────
#
# বাংলা: admin gate-এ "7 দিন মনে রাখো" চালু করলে ব্রাউজার-চেনা টোকেনের SHA-256
# হ্যাশ ডাটাবেসে সংরণ হয় (raw token কখনো সেভ হয় না)। ফলে নির্দিষ্ট সময়ের
# মধ্যে বার বার authentication code দিতে হয় না — এবং টোকেনটি শুধুই সার্ভার-
# সাইড যাচাইয়ে ব্যবহৃত হয় (ক্লায়েন্ট-সাইড trust timestamp সম্পূর্ণ বাদ)।


def save_trusted_browser(
    token_hash: str,
    email: str,
    expires_at: float,
    user_agent: Optional[str] = None,
    browser_id: Optional[str] = None,
    uid: Optional[str] = None,
) -> None:
    """Persist a hashed trusted-browser token with its fixed expiry.

    বাংলা: raw টোকেন কখনো সেভ হয় না — শুধু SHA-256 হ্যাশ। browser_id/uid
    ম্যানেজমেন্ট (লিস্ট/রিভোক) এন্ডপয়েন্টের জন্য রাখা হয়।
    """
    now = time.time()
    with get_db() as conn:
        if conn is not None:
            conn.execute(
                """
                INSERT INTO trusted_browsers (token_hash, browser_id, uid, email, user_agent, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(token_hash) DO UPDATE SET
                    email = excluded.email,
                    user_agent = excluded.user_agent,
                    expires_at = excluded.expires_at;
                """,
                (
                    token_hash,
                    browser_id or token_hash[:32],
                    uid or "admin-root-001",
                    email,
                    (user_agent or "")[:200],
                    now,
                    expires_at,
                ),
            )
        else:
            _MEM_FALLBACK["trusted_browsers"][token_hash] = {
                "id": browser_id or token_hash[:32],
                "uid": uid or "admin-root-001",
                "email": email,
                "user_agent": (user_agent or "")[:200],
                "created_at": now,
                "expires_at": expires_at,
                "last_used_at": None,
                "revoked": False,
            }


def get_valid_trusted_browser(token_hash: str) -> Optional[Dict[str, Any]]:
    """Return the trusted-browser record if present and unexpired, else None.

    Expired rows are lazily deleted on lookup (fail-closed: an expired token
    never authenticates, even if the purge has not run yet).
    """
    now = time.time()
    with get_db() as conn:
        if conn is not None:
            row = conn.execute(
                "SELECT token_hash, email, expires_at, browser_id, uid, revoked FROM trusted_browsers WHERE token_hash = ?;",
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            if row["revoked"]:
                return None
            if float(row["expires_at"]) <= now:
                conn.execute("DELETE FROM trusted_browsers WHERE token_hash = ?;", (token_hash,))
                return None
            conn.execute(
                "UPDATE trusted_browsers SET last_used_at = ? WHERE token_hash = ?;",
                (now, token_hash),
            )
            return {
                "email": row["email"],
                "expires_at": float(row["expires_at"]),
                "browser_id": row["browser_id"],
                "uid": row["uid"],
            }
        else:
            record = _MEM_FALLBACK["trusted_browsers"].get(token_hash)
            if not record:
                return None
            if record.get("revoked", False):
                return None
            if float(record.get("expires_at", 0)) <= now:
                _MEM_FALLBACK["trusted_browsers"].pop(token_hash, None)
                return None
            record["last_used_at"] = now
            return {
                "email": record["email"],
                "expires_at": float(record["expires_at"]),
                "browser_id": record.get("id"),
                "uid": record.get("uid"),
            }


def delete_trusted_browser(token_hash: str) -> bool:
    """Revoke a single trusted-browser token by hash. Returns True if a row was removed."""
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute("DELETE FROM trusted_browsers WHERE token_hash = ?;", (token_hash,))
            return cur.rowcount > 0
        else:
            return _MEM_FALLBACK["trusted_browsers"].pop(token_hash, None) is not None


def revoke_trusted_browser_by_hash(token_hash: str) -> bool:
    """Soft-revoke (keep row for audit) — verify refuses revoked tokens."""
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute(
                "UPDATE trusted_browsers SET revoked = 1 WHERE token_hash = ?;",
                (token_hash,),
            )
            return cur.rowcount > 0
        else:
            record = _MEM_FALLBACK["trusted_browsers"].get(token_hash)
            if not record:
                return False
            record["revoked"] = True
            return True


def list_trusted_browsers_for_user(uid: str) -> List[Dict[str, Any]]:
    """Active (unexpired, unrevoked) trusted browsers for a uid — for the management UI."""
    now = time.time()
    with get_db() as conn:
        if conn is not None:
            rows = conn.execute(
                """
                SELECT browser_id, created_at FROM trusted_browsers
                WHERE uid = ? AND revoked = 0 AND expires_at > ?
                ORDER BY created_at DESC;
                """,
                (uid, now),
            ).fetchall()
            return [
                {"id": r["browser_id"], "created_at": float(r["created_at"])}
                for r in rows
            ]
        else:
            return [
                {"id": r.get("id"), "created_at": float(r.get("created_at", 0))}
                for r in _MEM_FALLBACK["trusted_browsers"].values()
                if r.get("uid") == uid and not r.get("revoked", False) and float(r.get("expires_at", 0)) > now
            ]


def revoke_trusted_browser_by_id(uid: str, browser_id: str) -> bool:
    """Soft-revoke one trusted browser by (uid, browser_id)."""
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute(
                "UPDATE trusted_browsers SET revoked = 1 WHERE uid = ? AND browser_id = ?;",
                (uid, browser_id),
            )
            return cur.rowcount > 0
        else:
            hit = False
            for r in _MEM_FALLBACK["trusted_browsers"].values():
                if r.get("uid") == uid and r.get("id") == browser_id:
                    r["revoked"] = True
                    hit = True
            return hit


def revoke_all_trusted_browsers_for_user(uid: str) -> int:
    """Soft-revoke every trusted browser of a uid. Returns the revoked count."""
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute(
                "UPDATE trusted_browsers SET revoked = 1 WHERE uid = ? AND revoked = 0;",
                (uid,),
            )
            return cur.rowcount
        else:
            count = 0
            for r in _MEM_FALLBACK["trusted_browsers"].values():
                if r.get("uid") == uid and not r.get("revoked", False):
                    r["revoked"] = True
                    count += 1
            return count


def purge_expired_trusted_browsers() -> int:
    """Delete all expired trusted-browser rows. Returns the number purged."""
    now = time.time()
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute("DELETE FROM trusted_browsers WHERE expires_at <= ?;", (now,))
            return cur.rowcount
        else:
            expired = [
                h for h, r in _MEM_FALLBACK["trusted_browsers"].items()
                if float(r.get("expires_at", 0)) <= now
            ]
            for h in expired:
                _MEM_FALLBACK["trusted_browsers"].pop(h, None)
            return len(expired)


# ── User Preferences & Tool Card Persistence ────────────────────────────────

import copy

DEFAULT_PREFERENCES: Dict[str, Any] = {
    "hidden_tool_cards": [],
    "pinned_tools": [],
    "theme": "cosmic-dark",
    "dashboard_layout": "standard",
    "auto_scroll": True,
}


def _default_prefs() -> Dict[str, Any]:
    return copy.deepcopy(DEFAULT_PREFERENCES)


def get_user_preferences(user_id: str = "usr-admin-primary") -> Dict[str, Any]:
    """Retrieves user preferences, returning defaults if not found."""
    with get_db() as conn:
        if conn is not None:
            row = conn.execute(
                "SELECT preferences_json, updated_at FROM user_preferences WHERE user_id = ?;",
                (user_id,),
            ).fetchone()
            if row:
                try:
                    loaded = json.loads(row["preferences_json"])
                    merged = {**_default_prefs(), **loaded}
                    return {
                        "user_id": user_id,
                        "preferences": merged,
                        "updated_at": row["updated_at"],
                    }
                except (TypeError, ValueError) as exc:
                    # বাংলা মন্তব্য: শুধু JSON-ভাঙা/non-object value default-এ
                    # ফেরাই; DB/অন্য error caller-এর fallback-এ যাবে।
                    logger.warning("Corrupt preferences JSON for %s (%s)", user_id, type(exc).__name__)
        else:
            if user_id in _MEM_FALLBACK["preferences"]:
                return {
                    "user_id": user_id,
                    "preferences": {**_default_prefs(), **_MEM_FALLBACK["preferences"][user_id]},
                    "updated_at": time.time(),
                }

    return {
        "user_id": user_id,
        "preferences": _default_prefs(),
        "updated_at": time.time(),
    }


def save_user_preferences(user_id: str, patch_data: Dict[str, Any]) -> Dict[str, Any]:
    """Merges and stores updated user preferences."""
    current = copy.deepcopy(get_user_preferences(user_id)["preferences"])

    # Support directly updating hidden_tool_cards
    if "hidden_tool_cards" in patch_data and isinstance(patch_data["hidden_tool_cards"], list):
        current["hidden_tool_cards"] = list(dict.fromkeys(patch_data["hidden_tool_cards"]))

    # Support action: "hide_tool" / "unhide_tool"
    action = patch_data.get("action")
    tool_id = patch_data.get("tool_id")
    if action == "hide_tool" and tool_id:
        if tool_id not in current["hidden_tool_cards"]:
            current["hidden_tool_cards"].append(tool_id)
    elif action == "unhide_tool" and tool_id:
        current["hidden_tool_cards"] = [t for t in current["hidden_tool_cards"] if t != tool_id]

    # Merge any other preference keys
    for k, v in patch_data.items():
        if k not in ("action", "tool_id", "user_id"):
            current[k] = v

    now = time.time()
    pref_str = json.dumps(current)

    with get_db() as conn:
        if conn is not None:
            conn.execute(
                """
                INSERT INTO user_preferences (user_id, preferences_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    preferences_json = excluded.preferences_json,
                    updated_at = excluded.updated_at;
                """,
                (user_id, pref_str, now),
            )
        else:
            _MEM_FALLBACK["preferences"][user_id] = current

    return {
        "user_id": user_id,
        "preferences": current,
        "updated_at": now,
    }


# ── User Passkeys Persistence ─────────────────────────────────────────────

def save_user_passkey(
    credential_id: str,
    user_id: str,
    role: str,
    public_key_spki: str,
    device_name: str,
    counter: int = 0,
) -> Dict[str, Any]:
    """Stores or updates a WebAuthn / Passkey credential."""
    now = time.time()
    with get_db() as conn:
        if conn is not None:
            conn.execute(
                """
                INSERT INTO user_passkeys (
                    credential_id, user_id, role, public_key_spki, counter, device_name, created_at, last_used_at, revoked
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(credential_id) DO UPDATE SET
                    counter = excluded.counter,
                    last_used_at = excluded.last_used_at,
                    device_name = excluded.device_name;
                """,
                (credential_id, user_id, role, public_key_spki, counter, device_name, now, now),
            )
        else:
            if "passkeys" not in _MEM_FALLBACK:
                _MEM_FALLBACK["passkeys"] = {}
            _MEM_FALLBACK["passkeys"][credential_id] = {
                "credential_id": credential_id,
                "user_id": user_id,
                "role": role,
                "public_key_spki": public_key_spki,
                "counter": counter,
                "device_name": device_name,
                "created_at": now,
                "last_used_at": now,
                "revoked": 0,
            }
    return {
        "credential_id": credential_id,
        "user_id": user_id,
        "role": role,
        "device_name": device_name,
        "created_at": now,
    }


def get_user_passkey(credential_id: str) -> Optional[Dict[str, Any]]:
    """Retrieves an active passkey record by credential_id."""
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute(
                "SELECT * FROM user_passkeys WHERE credential_id = ? AND revoked = 0;",
                (credential_id,),
            )
            row = cur.fetchone()
            if row:
                return dict(row)
        else:
            passkeys = _MEM_FALLBACK.get("passkeys", {})
            pk = passkeys.get(credential_id)
            if pk and not pk.get("revoked"):
                return dict(pk)
    return None


def update_passkey_usage(credential_id: str, new_counter: int) -> None:
    """Updates sign counter and last_used_at timestamp."""
    now = time.time()
    with get_db() as conn:
        if conn is not None:
            conn.execute(
                "UPDATE user_passkeys SET counter = ?, last_used_at = ? WHERE credential_id = ?;",
                (new_counter, now, credential_id),
            )
        else:
            if "passkeys" in _MEM_FALLBACK and credential_id in _MEM_FALLBACK["passkeys"]:
                _MEM_FALLBACK["passkeys"][credential_id]["counter"] = new_counter
                _MEM_FALLBACK["passkeys"][credential_id]["last_used_at"] = now


def list_user_passkeys(user_id: str) -> List[Dict[str, Any]]:
    """Lists all active registered passkeys for a user."""
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute(
                "SELECT credential_id, user_id, role, device_name, created_at, last_used_at FROM user_passkeys WHERE user_id = ? AND revoked = 0 ORDER BY created_at DESC;",
                (user_id,),
            )
            return [dict(row) for row in cur.fetchall()]
        else:
            passkeys = _MEM_FALLBACK.get("passkeys", {})
            return [
                {
                    "credential_id": p["credential_id"],
                    "user_id": p["user_id"],
                    "role": p["role"],
                    "device_name": p["device_name"],
                    "created_at": p["created_at"],
                    "last_used_at": p["last_used_at"],
                }
                for p in passkeys.values()
                if p["user_id"] == user_id and not p.get("revoked")
            ]


def revoke_user_passkey(credential_id: str, user_id: str) -> bool:
    """Revokes a specific passkey belonging to a user."""
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute(
                "UPDATE user_passkeys SET revoked = 1 WHERE credential_id = ? AND user_id = ?;",
                (credential_id, user_id),
            )
            return cur.rowcount > 0
        else:
            passkeys = _MEM_FALLBACK.get("passkeys", {})
            if credential_id in passkeys and passkeys[credential_id]["user_id"] == user_id:
                passkeys[credential_id]["revoked"] = 1
                return True
    return False


# ── User Registration Persistence ────────────────────────────────────────────
# Public registration must create a REAL durable record: unique email,
# hashed password, and a stable user_id. The old flow returned a fresh
# int(time.time())-derived id with no persistence, which allowed duplicate
# registrations and lost account state on restart.

def _hash_password(password: str) -> str:
    """Hash a password with scrypt (delegates to gateway.service.password_hashing)."""
    return _scrypt_hash(password)


def _verify_password_hash(password: str, stored: str) -> bool:
    """Verify a stored scrypt hash or legacy salted-SHA256 hash."""
    return verify_password(password, stored)


def get_user_by_id(user_id: str) -> Optional[Dict[str, Any]]:
    """Look up a registered user by stable user_id (never returns password_hash)."""
    user_id = (user_id or "").strip()
    if not user_id:
        return None
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute(
                "SELECT user_id, email, name, role, verified, created_at, updated_at FROM users WHERE user_id = ?;",
                (user_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None
        user = _MEM_FALLBACK.get("users", {}).get(user_id)
        if isinstance(user, dict):
            return {k: v for k, v in user.items() if k != "password_hash"}
    return None


def get_user_by_email(email: str) -> Optional[Dict[str, Any]]:
    """Look up a registered user by email (case-insensitive)."""
    email = (email or "").strip().lower()
    if not email:
        return None
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute(
                "SELECT user_id, email, name, role, verified, created_at, updated_at FROM users WHERE lower(email) = ?;",
                (email,),
            )
            row = cur.fetchone()
            return dict(row) if row else None
        else:
            for u in _MEM_FALLBACK.get("users", {}).values():
                if str(u.get("email", "")).lower() == email:
                    return dict(u)
    return None


def create_user(email: str, password: str, name: str = "", role: str = "user") -> Dict[str, Any]:
    """Create a durable user record. Raises ValueError on duplicate email."""
    email = (email or "").strip().lower()
    if not email or "@" not in email:
        raise ValueError("Valid email address is required")
    if len(password) < 6:
        raise ValueError("Password must be at least 6 characters")

    if get_user_by_email(email) is not None:
        raise ValueError("Email already registered")

    user_id = f"usr-{uuid.uuid4().hex[:12]}"
    now = time.time()
    record = {
        "user_id": user_id,
        "email": email,
        "password_hash": _hash_password(password),
        "name": name or (email.split("@")[0].capitalize() if "@" in email else "User"),
        "role": role,
        "verified": 0,
        "created_at": now,
        "updated_at": now,
    }
    with get_db() as conn:
        if conn is not None:
            try:
                conn.execute(
                    "INSERT INTO users (user_id, email, password_hash, name, role, verified, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
                    (
                        record["user_id"],
                        record["email"],
                        record["password_hash"],
                        record["name"],
                        record["role"],
                        record["verified"],
                        record["created_at"],
                        record["updated_at"],
                    ),
                )
            except sqlite3.IntegrityError as exc:
                # Race: another request registered the same email between the
                # lookup above and this INSERT. Map to the same ValueError contract.
                raise ValueError("Email already registered") from exc
        else:
            _MEM_FALLBACK.setdefault("users", {})[user_id] = dict(record)
    return record


def _upgrade_password_hash(user_id: str, password_hash: str) -> None:
    """Persist a re-hashed password after a successful legacy login."""
    now = time.time()
    mem_user = _MEM_FALLBACK.get("users", {}).get(user_id)
    if isinstance(mem_user, dict):
        mem_user["password_hash"] = password_hash
        mem_user["updated_at"] = now
    with get_db() as conn:
        if conn is not None:
            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE user_id = ?;",
                (password_hash, now, user_id),
            )


def verify_user_password(email: str, password: str) -> Optional[Dict[str, Any]]:
    """Authenticate a registered user by email+password. Returns user record or None."""
    user = get_user_by_email(email)
    if user is None:
        return None
    stored = _MEM_FALLBACK.get("users", {}).get(user["user_id"], {}).get("password_hash")
    if stored is None:
        with get_db() as conn:
            if conn is not None:
                cur = conn.execute(
                    "SELECT password_hash FROM users WHERE user_id = ?;",
                    (user["user_id"],),
                )
                row = cur.fetchone()
                stored = row["password_hash"] if row else None
    if not stored or not _verify_password_hash(password, stored):
        return None
    if needs_rehash(stored):
        try:
            _upgrade_password_hash(user["user_id"], _hash_password(password))
        except Exception as exc:  # rehash is best-effort; login already verified
            logger.warning("Password hash upgrade failed (%s)", type(exc).__name__)
    return user


# ── Guest token persistence (signed short-lived guest sessions) ─────────────

def save_guest_token(user_id: str, token: str, ttl_seconds: int = 300) -> None:
    """Persist a signed guest session token for auth verification."""
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = time.time()
    with get_db() as conn:
        if conn is not None:
            conn.execute(
                "INSERT OR REPLACE INTO guest_tokens (token_hash, user_id, created_at, expires_at, revoked) "
                "VALUES (?, ?, ?, ?, 0);",
                (token_hash, user_id, now, now + ttl_seconds),
            )
        else:
            _MEM_FALLBACK.setdefault("guest_tokens", {})[token_hash] = {
                "token_hash": token_hash,
                "user_id": user_id,
                "created_at": now,
                "expires_at": now + ttl_seconds,
                "revoked": 0,
            }


def verify_guest_token(token: str) -> Optional[str]:
    """Return the user_id bound to a signed guest token, or None if invalid/expired."""
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = time.time()
    with get_db() as conn:
        if conn is not None:
            cur = conn.execute(
                "SELECT user_id, expires_at, revoked FROM guest_tokens WHERE token_hash = ?;",
                (token_hash,),
            )
            row = cur.fetchone()
        else:
            row = _MEM_FALLBACK.get("guest_tokens", {}).get(token_hash)
    if not row:
        return None
    if row.get("revoked"):
        return None
    if float(row.get("expires_at", 0)) < now:
        return None
    return row.get("user_id")


# ── User Stores (Knowledge, Webhooks, API Keys, Projects) ─────────────────

ALLOWED_USER_STORES = frozenset({
    "user_knowledge",
    "user_webhooks",
    "user_api_keys",
    "user_projects",
})


class UserStoreUnavailable(RuntimeError):
    """The private user store could not provide a complete, durable result."""


@contextmanager
def _user_store_db():
    try:
        with get_db() as conn:
            if conn is None:
                raise UserStoreUnavailable("User store unavailable")
            yield conn
    except (UserStoreUnavailable, PermissionError):
        raise
    except Exception as exc:
        logger.error("User store database operation failed (%s)", type(exc).__name__)
        raise UserStoreUnavailable("User store unavailable") from exc


def _decode_user_store_record(value: str) -> Dict[str, Any]:
    try:
        record = json.loads(value)
        if not isinstance(record, dict):
            raise ValueError("User store record must be an object")
        return record
    except (ValueError, TypeError) as exc:
        # Never return an incomplete list or a fake missing record.
        logger.error("User store contains an invalid record (%s)", type(exc).__name__)
        raise UserStoreUnavailable("User store data unavailable") from exc


def _check_user_store_table(table_name: str) -> None:
    if table_name not in ALLOWED_USER_STORES:
        raise ValueError(f"Invalid store table: {table_name}")


def list_user_store(table_name: str, user_id: str) -> List[Dict[str, Any]]:
    _check_user_store_table(table_name)
    with _user_store_db() as conn:
        cursor = conn.execute(
            f"SELECT data_json FROM {table_name} WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        )
        return [_decode_user_store_record(row["data_json"]) for row in cursor.fetchall()]


def get_user_store_record(table_name: str, user_id: str, record_id: str) -> Optional[Dict[str, Any]]:
    _check_user_store_table(table_name)
    with _user_store_db() as conn:
        row = conn.execute(
            f"SELECT data_json FROM {table_name} WHERE user_id = ? AND id = ?",
            (user_id, record_id),
        ).fetchone()
        return _decode_user_store_record(row["data_json"]) if row else None


def save_user_store_records(
    table_name: str, user_id: str, records: List[tuple[str, Dict[str, Any]]]
) -> List[Dict[str, Any]]:
    """Commit a batch atomically, including owner-collision checks."""
    _check_user_store_table(table_name)
    payloads = []
    with _user_store_db() as conn:
        for record_id, data in records:
            now = time.time()
            payload = dict(data)
            payload["id"] = record_id
            payload.setdefault("created_at", now)
            payload["updated_at"] = now
            cursor = conn.execute(
                f"""
                INSERT INTO {table_name} (id, user_id, data_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    data_json = excluded.data_json,
                    updated_at = excluded.updated_at
                WHERE user_id = excluded.user_id
                """,
                (record_id, user_id, json.dumps(payload), now, now),
            )
            if cursor.rowcount != 1:
                raise PermissionError("User store record unavailable")
            payloads.append(payload)
    return payloads


def save_user_store_record(
    table_name: str, user_id: str, record_id: str, data: Dict[str, Any]
) -> Dict[str, Any]:
    return save_user_store_records(table_name, user_id, [(record_id, data)])[0]


def delete_user_store_record(table_name: str, user_id: str, record_id: str) -> bool:
    _check_user_store_table(table_name)
    with _user_store_db() as conn:
        cursor = conn.execute(
            f"DELETE FROM {table_name} WHERE user_id = ? AND id = ?",
            (user_id, record_id),
        )
        return cursor.rowcount > 0



# ── Global App Settings (control-plane key/value) ─────────────────────────
# Admin control-plane toggles (e.g. safety-mode) are global, not per-user, so
# they need a durable key/value store rather than a user-scoped table.

def get_setting(key: str, default: Any = None) -> Any:
    """Return a persisted global setting value, or `default` if absent."""
    if _USE_MEM_FALLBACK:
        return _MEM_FALLBACK.setdefault("app_settings", {}).get(key, default)
    try:
        with get_db() as conn:
            if conn is None:
                return _MEM_FALLBACK.setdefault("app_settings", {}).get(key, default)
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?;", (key,)
            ).fetchone()
            if row:
                try:
                    return json.loads(row["value_json"])
                except (TypeError, ValueError):
                    # বাংলা মন্তব্য: corrupt setting JSON শুধু default-এ;
                    # DB error বাইরের fallback-এ পৌঁছাবে।
                    return default
            return default
    except Exception as exc:
        logger.warning(f"Error fetching setting {key}: {exc}")
        return _MEM_FALLBACK.setdefault("app_settings", {}).get(key, default)


def set_setting(key: str, value: Any) -> None:
    """Persist a global setting value (JSON-encoded)."""
    now = time.time()
    value_json = json.dumps(value)
    if _USE_MEM_FALLBACK:
        _MEM_FALLBACK.setdefault("app_settings", {})[key] = value
        return
    try:
        with get_db() as conn:
            if conn is None:
                _MEM_FALLBACK.setdefault("app_settings", {})[key] = value
                return
            conn.execute(
                "INSERT INTO app_settings (key, value_json, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at;",
                (key, value_json, now),
            )
    except Exception as exc:
        logger.warning(f"Error saving setting {key}: {exc}")
        _MEM_FALLBACK.setdefault("app_settings", {})[key] = value

# Schema initialization is lazy (see get_db / init_db) — no import-time DB I/O.

