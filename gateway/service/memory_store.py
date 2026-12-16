"""gateway/service/memory_store.py - Canonical 3-tier memory store (spec Phase 3)."""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

try:
    from .user_memory_engine import (
        extract_durable_user_memories,
        fetch_cloud_user_memories,
        is_safe_memory_text,
        sync_cloud_user_memory_forget,
        sync_cloud_user_memory_upsert,
    )
except ImportError:
    from user_memory_engine import (  # type: ignore[no-redef]
        extract_durable_user_memories,
        fetch_cloud_user_memories,
        is_safe_memory_text,
        sync_cloud_user_memory_forget,
        sync_cloud_user_memory_upsert,
    )

logger = logging.getLogger("supremeai.memory_store")


def _resolve_db_path() -> str:
    """Audit P1-20 fix: memory must survive container restarts.

    Resolution order:
      1. ``SUPREMEAI_CANONICAL_DB_PATH`` explicit override (unchanged).
      2. ``SUPREMEAI_DATA_DIR`` (mount a Render persistent disk here).
      3. ``./data/`` relative to the service working directory — persists
         across deploys whenever the platform keeps the workspace, and is
         volume-mountable on Render.
      ``/tmp`` is now the LAST fallback only (previous default), since a
      tmpfs wipe destroys every conversation and user memory.
    """
    explicit = os.getenv("SUPREMEAI_CANONICAL_DB_PATH", "").strip()
    if explicit:
        return explicit
    candidates = []
    data_dir = os.getenv("SUPREMEAI_DATA_DIR", "").strip()
    if data_dir:
        candidates.append(Path(data_dir) / "supremeai_canonical.db")
    candidates.append(Path.cwd() / "data" / "supremeai_canonical.db")
    candidates.append(Path(tempfile.gettempdir()) / "supremeai_canonical.db")
    for candidate in candidates:
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            probe = candidate.parent / ".write_probe"
            probe.touch()
            probe.unlink()
            return str(candidate)
        except OSError:
            continue
    return str(candidates[-1])


_DB_PATH: str | None = None  # resolved lazily (first DB access), never at import
_LOCK = threading.RLock()
_MEM = {
    "conversations": {},
    "messages": {},
    "user_memories": {},
    "provider_attempts": [],
}
_USE_MEM = False


_FAILED_PATHS: set[str] = set()
_SCHEMA_READY: set[str] = set()


def _current_db_path() -> str:
    """Resolve and cache the canonical DB path on first use (no import-time I/O)."""
    global _DB_PATH
    if _DB_PATH is None:
        _DB_PATH = _resolve_db_path()
    return _DB_PATH


def _open_connection(target_path: str):
    try:
        conn = sqlite3.connect(target_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn
    except Exception as exc:
        # বাংলা মন্তব্য: বিচ্ছিন্ন memory fallback মালিকানার প্রমাণ দিতে পারে না।
        logger.warning("Canonical SQLite unavailable (%s)", type(exc).__name__)
        raise RuntimeError("Canonical database unavailable") from exc


def _apply_schema(target_path: str) -> None:
    conn = _open_connection(target_path)
    try:
        conn.executescript(_SCHEMA_SQL)
        conn.commit()
    finally:
        try:
            conn.close()
        except Exception as cl_exc:
            logger.debug("Memory store close failed (%s)", type(cl_exc).__name__)


def _connect(db_path=None):
    target_path = db_path or _current_db_path()
    if target_path in _FAILED_PATHS:
        raise RuntimeError("Canonical database initialization failed")
    if target_path not in _SCHEMA_READY:
        try:
            _apply_schema(target_path)
        except RuntimeError:
            raise  # connection unavailable — fail closed, retry on next call
        except Exception as exc:
            logger.warning("Canonical DB init failed (%s); storage will fail closed.", type(exc).__name__)
            _FAILED_PATHS.add(target_path)
            raise RuntimeError("Canonical database initialization failed") from exc
        _SCHEMA_READY.add(target_path)
    return _open_connection(target_path)


@contextmanager
def _db(db_path=None):
    conn = _connect(db_path=db_path)
    if conn is None:
        yield None
        return
    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception as rb_exc:
            logger.debug("Memory store rollback failed (%s)", type(rb_exc).__name__)
        raise
    finally:
        try:
            conn.close()
        except Exception as cl_exc:
            logger.debug("Memory store close failed (%s)", type(cl_exc).__name__)


_SCHEMA_SQL = """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    title TEXT DEFAULT 'New Conversation',
                    summary TEXT DEFAULT '',
                    language_pref TEXT DEFAULT 'bn',
                    response_style TEXT DEFAULT 'technical-architect',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    metadata_json TEXT
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('system','user','assistant')),
                    content TEXT NOT NULL,
                    provider TEXT DEFAULT 'supremeai-core',
                    model TEXT DEFAULT 'auto',
                    sequence_no INTEGER NOT NULL,
                    created_at REAL NOT NULL,
                    metadata_json TEXT DEFAULT '{}',
                    CONSTRAINT uq_conv_sequence UNIQUE (conversation_id, sequence_no)
                );
                CREATE TABLE IF NOT EXISTS user_memories (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    memory_key TEXT NOT NULL,
                    memory_value TEXT NOT NULL,
                    confidence REAL DEFAULT 0.95,
                    source_conv_id TEXT,
                    updated_at REAL NOT NULL,
                    CONSTRAINT uq_user_memory_key UNIQUE (user_id, memory_key)
                );
                CREATE TABLE IF NOT EXISTS personal_memory_consent (
                    user_id TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS personal_memory_v1 (
                    user_id TEXT NOT NULL,
                    memory_key TEXT NOT NULL,
                    memory_value TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, memory_key)
                );
                CREATE TABLE IF NOT EXISTS provider_attempts (
                    id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT,
                    status_code INTEGER NOT NULL,
                    latency_ms INTEGER NOT NULL,
                    error_message TEXT,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_msg_conv_seq ON messages(conversation_id, sequence_no);
                CREATE INDEX IF NOT EXISTS idx_mem_user ON user_memories(user_id);
                """


def init_db(db_path=None):
    """Create the canonical schema for one database path (lazy; safe to call repeatedly)."""
    target_path = db_path or _current_db_path()
    if target_path in _FAILED_PATHS:
        return
    try:
        _apply_schema(target_path)
        _SCHEMA_READY.add(target_path)
    except RuntimeError as exc:
        logger.warning("Canonical DB init failed (%s); storage will fail closed.", type(exc).__name__)
        _FAILED_PATHS.add(target_path)
    except Exception as exc:
        logger.warning("Canonical DB init failed (%s); storage will fail closed.", type(exc).__name__)
        _FAILED_PATHS.add(target_path)


class CanonicalMemoryStore:
    def __init__(self, db_path=None):
        # Path resolution and schema creation are lazy (first DB access).
        self.db_path = db_path

    @property
    def resolved_db_path(self):
        return self.db_path or _current_db_path()

    @contextmanager
    def _conn(self):
        with _db(self.db_path or _current_db_path()) as conn:
            yield conn

    def save_conversation(self, conversation_id, user_id="usr-admin-primary", title=None, summary=None, language_pref=None, response_style=None, metadata=None):
        if not user_id:
            raise PermissionError("Conversation owner is required")
        now = time.time()
        with _LOCK:
            with self._conn() as conn:
                if conn is not None:
                    # বাংলা মন্তব্য: SQLite-তে মালিকানা যাচাই ও upsert একই statement-এ রাখি।
                    result = conn.execute(
                        """
                        INSERT INTO conversations (id, user_id, title, summary, language_pref, response_style, created_at, updated_at, metadata_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            title = COALESCE(?, conversations.title),
                            summary = COALESCE(?, conversations.summary),
                            language_pref = COALESCE(?, conversations.language_pref),
                            response_style = COALESCE(?, conversations.response_style),
                            updated_at = excluded.updated_at,
                            metadata_json = COALESCE(?, conversations.metadata_json)
                        WHERE conversations.user_id = excluded.user_id;
                        """,
                        (
                            conversation_id,
                            user_id,
                            (title or "New Conversation")[:120],
                            summary or "",
                            language_pref or "bn",
                            response_style or "technical-architect",
                            now,
                            now,
                            json.dumps(metadata or {}),
                            title[:120] if title is not None else None,
                            summary,
                            language_pref,
                            response_style,
                            json.dumps(metadata) if metadata is not None else None,
                        ),
                    )
                    if result.rowcount != 1:
                        raise PermissionError("Conversation is not owned by this user")
                else:
                    existing = _MEM["conversations"].get(conversation_id)
                    if existing is not None and existing.get("user_id") != user_id:
                        raise PermissionError("Conversation is not owned by this user")
                    mem = _MEM["conversations"].setdefault(
                        conversation_id,
                        {
                            "id": conversation_id,
                            "user_id": user_id,
                            "title": (title or "New Conversation")[:120],
                            "summary": summary or "",
                            "language_pref": language_pref or "bn",
                            "response_style": response_style or "technical-architect",
                            "created_at": now,
                            "updated_at": now,
                            "metadata": metadata or {},
                            "messages": [],
                        },
                    )
                    mem["updated_at"] = now
                    if title:
                        mem["title"] = title[:120]
                    if summary is not None:
                        mem["summary"] = summary
            return {"id": conversation_id, "updated_at": now}

    def get_conversation(self, conversation_id, user_id=None):
        with _LOCK:
            with self._conn() as conn:
                if conn is not None:
                    q = "SELECT * FROM conversations WHERE id = ?"
                    params = [conversation_id]
                    if user_id:
                        q += " AND user_id = ?"
                        params.append(user_id)
                    row = conn.execute(q, params).fetchone()
                    if not row:
                        return None
                    # বাংলা মন্তব্য: পুরোনো ভুল লেখায় অন্য ইউজারের সারি থাকলেও তা পাঠানো যাবে না।
                    msgs = conn.execute(
                        "SELECT * FROM messages WHERE conversation_id = ? AND user_id = ? ORDER BY sequence_no ASC, created_at ASC;",
                        (conversation_id, row["user_id"]),
                    ).fetchall()
                    messages = [
                        {
                            "id": m["id"],
                            "conversation_id": m["conversation_id"],
                            "user_id": m["user_id"],
                            "role": m["role"],
                            "content": m["content"],
                            "provider": m["provider"],
                            "model": m["model"],
                            "sequence_no": m["sequence_no"],
                            "created_at": m["created_at"],
                            "metadata": json.loads(m["metadata_json"] or "{}"),
                        }
                        for m in msgs
                    ]
                    return {
                        "id": row["id"],
                        "user_id": row["user_id"],
                        "title": row["title"],
                        "summary": row["summary"],
                        "language_pref": row["language_pref"],
                        "response_style": row["response_style"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "metadata": json.loads(row["metadata_json"] or "{}"),
                        "messages": messages,
                    }
                else:
                    conv = _MEM["conversations"].get(conversation_id)
                    if not conv:
                        return None
                    if user_id and conv.get("user_id") != user_id:
                        return None
                    return {
                        **conv,
                        "messages": [dict(m) for m in _MEM["messages"].get(conversation_id, [])
                                     if m.get("user_id") == conv.get("user_id")],
                    }

    def get_recent_history(self, conversation_id, limit=10, user_id=None):
        conv = self.get_conversation(conversation_id, user_id=user_id)
        if not conv:
            return []
        msgs = conv.get("messages", [])
        if limit and limit > 0:
            msgs = msgs[-limit:]
        return [dict(m) for m in msgs]

    def _next_sequence(self, conn, conversation_id):
        if conn is not None:
            row = conn.execute(
                "SELECT COALESCE(MAX(sequence_no), 0) AS mx FROM messages WHERE conversation_id = ?;",
                (conversation_id,),
            ).fetchone()
            return int(row["mx"] or 0) + 1
        msgs = _MEM["messages"].get(conversation_id, [])
        if not msgs:
            return 1
        return max(m.get("sequence_no", 0) for m in msgs) + 1

    def append_canonical_message(self, conversation_id, role, content, user_id="usr-admin-primary", provider="supremeai-core", model="auto", sequence_no=None, metadata=None, title=None):
        if role not in ("system", "user", "assistant"):
            raise ValueError(f"invalid role: {role}")
        self.save_conversation(conversation_id, user_id=user_id, title=title)
        now = time.time()
        mid = "msg-" + uuid.uuid4().hex[:12]
        with _LOCK:
            with self._conn() as conn:
                if conn is not None:
                    # Acquire the SQLite write lock before checking ownership and choosing
                    # a sequence, including across separate worker processes.
                    conn.execute("BEGIN IMMEDIATE")
                    owner = conn.execute("SELECT user_id FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
                    if not owner or owner["user_id"] != user_id:
                        raise PermissionError("Conversation is not owned by this user")
                    if sequence_no is None:
                        sequence_no = self._next_sequence(conn, conversation_id)
                    conn.execute(
                        """
                        INSERT INTO messages (id, conversation_id, user_id, role, content, provider, model, sequence_no, created_at, metadata_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (mid, conversation_id, user_id, role, content, provider, model, sequence_no, now, json.dumps(metadata or {})),
                    )
                else:
                    owner = _MEM["conversations"].get(conversation_id)
                    if not owner or owner.get("user_id") != user_id:
                        raise PermissionError("Conversation is not owned by this user")
                    if conversation_id not in _MEM["messages"]:
                        _MEM["messages"][conversation_id] = []
                    if sequence_no is None:
                        sequence_no = self._next_sequence(None, conversation_id)
                    _MEM["messages"][conversation_id].append(
                        {
                            "id": mid,
                            "conversation_id": conversation_id,
                            "user_id": user_id,
                            "role": role,
                            "content": content,
                            "provider": provider,
                            "model": model,
                            "sequence_no": sequence_no,
                            "created_at": now,
                            "metadata": metadata or {},
                        }
                    )
        return {
            "id": mid,
            "conversation_id": conversation_id,
            "user_id": user_id,
            "role": role,
            "content": content,
            "provider": provider,
            "model": model,
            "sequence_no": sequence_no,
            "created_at": now,
            "metadata": metadata or {},
        }

    def set_personal_memory_consent(self, user_id, enabled):
        if not user_id or type(enabled) is not bool:
            raise ValueError("Verified user and boolean consent are required")
        now = time.time()
        with _LOCK, self._conn() as conn:
            if conn is None:
                raise RuntimeError("Personal memory storage unavailable")
            conn.execute(
                """INSERT INTO personal_memory_consent (user_id, enabled, updated_at)
                   VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET
                   enabled = excluded.enabled, updated_at = excluded.updated_at""",
                (user_id, int(enabled), now),
            )
        return {"enabled": enabled, "updated_at": now}

    def get_personal_memory_state(self, user_id, include_disabled=False):
        if not user_id:
            raise ValueError("Verified user is required")
        with _LOCK, self._conn() as conn:
            if conn is None:
                raise RuntimeError("Personal memory storage unavailable")
            conn.execute("BEGIN")
            consent = conn.execute(
                "SELECT enabled, updated_at FROM personal_memory_consent WHERE user_id = ?", (user_id,)
            ).fetchone()
            enabled = bool(consent and consent["enabled"] == 1)
            rows = []
            if enabled or include_disabled:
                rows = conn.execute(
                    "SELECT memory_key, memory_value, updated_at FROM personal_memory_v1 "
                    "WHERE user_id = ? ORDER BY memory_key", (user_id,)
                ).fetchall()
            return {"enabled": enabled, "updated_at": consent["updated_at"] if consent else None,
                    "memories": [dict(row) for row in rows]}

    def ingest_consented_personal_memory(self, user_id, messages):
        """Only the latest user turn, local store only; consent checked in the write transaction."""
        if not user_id or not isinstance(messages, list):
            return []
        latest = messages[-1] if messages else None
        if not isinstance(latest, dict) or latest.get("role") != "user" or not isinstance(latest.get("content"), str):
            return []
        operations = extract_durable_user_memories([latest])
        allowed = {"preferred_language", "response_style_pref", "tech_stack", "user_name", "user_role"}
        applied = []
        with _LOCK, self._conn() as conn:
            if conn is None:
                raise RuntimeError("Personal memory storage unavailable")
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT enabled FROM personal_memory_consent WHERE user_id = ?", (user_id,)).fetchone()
            enabled = bool(row and row["enabled"] == 1)
            for op in operations:
                if op.key not in allowed:
                    continue
                if op.op == "forget":
                    # A deletion request remains possible after opt-out.
                    conn.execute("DELETE FROM personal_memory_v1 WHERE user_id = ? AND memory_key = ?", (user_id, op.key))
                    applied.append({"op": "forget", "key": op.key})
                elif enabled and op.op == "upsert" and is_safe_memory_text(op.value):
                    conn.execute(
                        """INSERT INTO personal_memory_v1 (user_id, memory_key, memory_value, updated_at)
                           VALUES (?, ?, ?, ?) ON CONFLICT(user_id, memory_key) DO UPDATE SET
                           memory_value = excluded.memory_value, updated_at = excluded.updated_at""",
                        (user_id, op.key, op.value, time.time()),
                    )
                    applied.append({"op": "upsert", "key": op.key})
        return applied

    def clear_personal_memory(self, user_id, memory_key=None):
        if not user_id:
            raise ValueError("Verified user is required")
        allowed = {"preferred_language", "response_style_pref", "tech_stack", "user_name", "user_role"}
        if memory_key is not None and memory_key not in allowed:
            raise ValueError("Unknown personal memory key")
        with _LOCK, self._conn() as conn:
            if conn is None:
                raise RuntimeError("Personal memory storage unavailable")
            if memory_key is None:
                result = conn.execute("DELETE FROM personal_memory_v1 WHERE user_id = ?", (user_id,))
            else:
                result = conn.execute("DELETE FROM personal_memory_v1 WHERE user_id = ? AND memory_key = ?", (user_id, memory_key))
            return result.rowcount

    def get_user_durable_memories(self, user_id):
        if not user_id:
            return []
        local_items = []
        with _LOCK:
            with self._conn() as conn:
                if conn is not None:
                    rows = conn.execute(
                        "SELECT * FROM user_memories WHERE user_id = ? ORDER BY updated_at DESC;",
                        (user_id,),
                    ).fetchall()
                    local_items = [
                        {
                            "id": r["id"],
                            "user_id": r["user_id"],
                            "memory_key": r["memory_key"],
                            "memory_value": r["memory_value"],
                            "confidence": r["confidence"],
                            "source_conv_id": r["source_conv_id"],
                            "updated_at": r["updated_at"],
                        }
                        for r in rows
                    ]
                else:
                    local_items = [dict(m) for m in _MEM["user_memories"].get(user_id, [])]

        # বাংলা মন্তব্য: লোকাল SQLite ও ক্লাউড Supabase মেমোরি মার্জ করা হয় যাতে কন্টেইনার রিস্টার্টেও স্মৃতি হারিয়ে না যায়।
        cloud_items = fetch_cloud_user_memories(str(user_id))
        if not cloud_items:
            return local_items
        merged_by_key = {m["memory_key"]: m for m in cloud_items if m.get("memory_key")}
        for item in local_items:
            mkey = item.get("memory_key")
            if not mkey:
                continue
            prev = merged_by_key.get(mkey)
            if prev is None or float(item.get("updated_at") or 0.0) >= float(prev.get("updated_at") or 0.0):
                merged_by_key[mkey] = item
        merged = list(merged_by_key.values())
        merged.sort(key=lambda r: float(r.get("updated_at") or 0.0), reverse=True)
        return merged

    def upsert_user_memory(
        self,
        user_id,
        memory_key,
        memory_value,
        confidence=0.95,
        source_conv_id=None,
        kind="preference",
        source_quote="",
    ):
        if not is_safe_memory_text(str(memory_value or "")):
            logger.warning("Blocked unsafe user memory candidate for key=%s", memory_key)
            return None
        now = time.time()
        mid = "mem-" + uuid.uuid4().hex[:12]
        with _LOCK:
            with self._conn() as conn:
                if conn is not None:
                    conn.execute(
                        """
                        INSERT INTO user_memories (id, user_id, memory_key, memory_value, confidence, source_conv_id, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(user_id, memory_key) DO UPDATE SET
                            memory_value = excluded.memory_value,
                            confidence = excluded.confidence,
                            source_conv_id = COALESCE(excluded.source_conv_id, user_memories.source_conv_id),
                            updated_at = excluded.updated_at;
                        """,
                        (mid, user_id, memory_key, memory_value, confidence, source_conv_id, now),
                    )
                else:
                    items = _MEM["user_memories"].setdefault(user_id, [])
                    items[:] = [m for m in items if m.get("memory_key") != memory_key]
                    items.append(
                        {
                            "id": mid,
                            "user_id": user_id,
                            "memory_key": memory_key,
                            "memory_value": memory_value,
                            "confidence": confidence,
                            "source_conv_id": source_conv_id,
                            "updated_at": now,
                        }
                    )
        sync_cloud_user_memory_upsert(
            user_id=str(user_id),
            memory_key=str(memory_key),
            memory_value=str(memory_value),
            confidence=float(confidence),
            source_conv_id=source_conv_id,
            kind=str(kind or "preference"),
            source_quote=str(source_quote or ""),
        )
        return {
            "id": mid,
            "user_id": user_id,
            "memory_key": memory_key,
            "memory_value": memory_value,
            "updated_at": now,
        }

    def delete_user_memory(self, user_id, memory_key):
        """বাংলা মন্তব্য: ইউজার ভুলে যেতে বললে লোকাল ও ক্লাউড উভয় স্টোর থেকে নির্দিষ্ট কী মুছে ফেলে।"""
        removed = False
        with _LOCK:
            with self._conn() as conn:
                if conn is not None:
                    cur = conn.execute(
                        "DELETE FROM user_memories WHERE user_id = ? AND memory_key = ?;",
                        (user_id, memory_key),
                    )
                    removed = (cur.rowcount or 0) > 0
                else:
                    items = _MEM["user_memories"].get(user_id, [])
                    before = len(items)
                    items[:] = [m for m in items if m.get("memory_key") != memory_key]
                    removed = len(items) < before
        cloud_removed = sync_cloud_user_memory_forget(str(user_id), str(memory_key))
        return removed or cloud_removed

    def ingest_turn_user_memories(self, user_id, messages, source_conv_id=None):
        """বাংলা মন্তব্য: চ্যাট টার্ন থেকে স্বয়ংক্রিয়ভাবে মূল ইউজার তথ্য শিখে নেয় বা আপডেট/ডিলিট করে।"""
        if not user_id or not isinstance(messages, list):
            return []
        ops = extract_durable_user_memories(messages)
        applied = []
        for op in ops:
            if op.op == "forget":
                if self.delete_user_memory(user_id, op.key):
                    applied.append({"op": "forget", "key": op.key})
            elif op.op == "upsert":
                saved = self.upsert_user_memory(
                    user_id=user_id,
                    memory_key=op.key,
                    memory_value=op.value,
                    confidence=op.confidence,
                    source_conv_id=source_conv_id,
                    kind=op.kind,
                    source_quote=op.source_quote,
                )
                if saved:
                    applied.append({"op": "upsert", "key": op.key, "value": op.value})
        return applied

    def log_provider_attempt(self, request_id, conversation_id, provider, status_code, latency_ms, model=None, error_message=None):
        now = time.time()
        aid = "pa-" + uuid.uuid4().hex[:12]
        with _LOCK:
            with self._conn() as conn:
                if conn is not None:
                    conn.execute(
                        """
                        INSERT INTO provider_attempts (id, request_id, conversation_id, provider, model, status_code, latency_ms, error_message, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (aid, request_id, conversation_id, provider, model, status_code, latency_ms, error_message, now),
                    )
                else:
                    _MEM["provider_attempts"].append(
                        {
                            "id": aid,
                            "request_id": request_id,
                            "conversation_id": conversation_id,
                            "provider": provider,
                            "model": model,
                            "status_code": status_code,
                            "latency_ms": latency_ms,
                            "error_message": error_message,
                            "created_at": now,
                        }
                    )

    def update_conversation_summary(self, conversation_id, summary, user_id=None):
        now = time.time()
        with _LOCK, self._conn() as conn:
            if conn is not None:
                q = "UPDATE conversations SET summary = ?, updated_at = ? WHERE id = ?"
                params = [summary, now, conversation_id]
                if user_id:
                    q += " AND user_id = ?"
                    params.append(user_id)
                conn.execute(q, params)
            else:
                conv = _MEM["conversations"].get(conversation_id)
                if conv:
                    conv["summary"] = summary
                    conv["updated_at"] = now


_DEFAULT_STORE = CanonicalMemoryStore()


def get_recent_history(conversation_id, limit=10, user_id=None):
    return _DEFAULT_STORE.get_recent_history(conversation_id, limit=limit, user_id=user_id)


def get_user_durable_memories(user_id):
    return _DEFAULT_STORE.get_user_durable_memories(user_id)


def get_personal_memory_state(*args, **kwargs):
    return _DEFAULT_STORE.get_personal_memory_state(*args, **kwargs)


def set_personal_memory_consent(*args, **kwargs):
    return _DEFAULT_STORE.set_personal_memory_consent(*args, **kwargs)


def ingest_consented_personal_memory(*args, **kwargs):
    return _DEFAULT_STORE.ingest_consented_personal_memory(*args, **kwargs)


def clear_personal_memory(*args, **kwargs):
    return _DEFAULT_STORE.clear_personal_memory(*args, **kwargs)


def append_canonical_message(*args, **kwargs):
    return _DEFAULT_STORE.append_canonical_message(*args, **kwargs)


def log_provider_attempt(*args, **kwargs):
    return _DEFAULT_STORE.log_provider_attempt(*args, **kwargs)


def upsert_user_memory(*args, **kwargs):
    return _DEFAULT_STORE.upsert_user_memory(*args, **kwargs)


def delete_user_memory(*args, **kwargs):
    return _DEFAULT_STORE.delete_user_memory(*args, **kwargs)


def ingest_turn_user_memories(*args, **kwargs):
    return _DEFAULT_STORE.ingest_turn_user_memories(*args, **kwargs)


def update_conversation_summary(*args, **kwargs):
    return _DEFAULT_STORE.update_conversation_summary(*args, **kwargs)


MemoryStore = CanonicalMemoryStore
memory_store = _DEFAULT_STORE

__all__ = [
    "CanonicalMemoryStore",
    "MemoryStore",
    "append_canonical_message",
    "delete_user_memory",
    "get_recent_history",
    "get_user_durable_memories",
    "ingest_turn_user_memories",
    "log_provider_attempt",
    "memory_store",
    "update_conversation_summary",
    "upsert_user_memory",
]
