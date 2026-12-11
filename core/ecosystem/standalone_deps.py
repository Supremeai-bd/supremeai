"""Shared env/auth/SQL helpers for the standalone ecosystem routers (#2078 D1 split).

বাংলা: চারটি রাউটার-সেকশনের পাশাপাশি composition root-ও এখান থেকে পড়ে —
তাই এটি ``standalone_app`` বা কোনো রাউটার ইমপোর্ট করে না (কোনো cycle নয়)।
"""

from __future__ import annotations

import os
import time
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel

from adaptive_engine._store import get_conn, jload
from ecosystem.users import User, UserRole, get_session_store

# ---------------------------------------------------------------------------
# Constants + env knobs
# ---------------------------------------------------------------------------

_START_TIME = time.time()
_VERSION = "1.0.0"

_REQUIRE_AUTH = os.getenv("ECOSYSTEM_REQUIRE_AUTH", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
_ALLOW_DELETE = os.getenv("ECOSYSTEM_ALLOW_DELETE", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
_ALLOW_SIGNUP = os.getenv("ECOSYSTEM_ALLOW_SIGNUP", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


# ---------------------------------------------------------------------------
# Auth helpers (Bearer token via Authorization header)
# ---------------------------------------------------------------------------


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    if not authorization.lower().startswith("bearer "):
        return None
    return authorization[7:].strip() or None


def _optional_user(request: Request) -> User | None:
    """Resolve the user from the Bearer token, or return None if absent/invalid."""
    tok = _extract_bearer(request.headers.get("Authorization"))
    if not tok:
        return None
    sess = get_session_store().validate(tok)
    return sess.user if sess else None


def _require_user(request: Request) -> User:
    user = _optional_user(request)
    if user is None:
        raise HTTPException(401, "authentication required")
    return user


def _require_admin(request: Request) -> User:
    user = _require_user(request)
    if user.role != UserRole.ADMIN:
        raise HTTPException(403, "admin role required")
    return user


def _dump(model: BaseModel | None) -> dict[str, Any] | None:
    """Pydantic model → dict with enums serialized as their values."""
    if model is None:
        return None
    return model.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Direct-SQL helpers — for things the registries don't expose
# ---------------------------------------------------------------------------


def _task_row_to_dict(r: Any) -> dict[str, Any]:
    """Build a JSON-friendly dict from a raw ecosystem_tasks row."""
    return {
        "task_id": r["task_id"],
        "goal": r["goal"],
        "owner": r["owner"],
        "scope": jload(r["scope"], {}),
        "state": r["state"],
        "plan": jload(r["plan"], {}),
        "capability_requirements": jload(r["capability_requirements"], []),
        "resource_id": r["resource_id"],
        "capability_id": r["capability_id"],
        "artifacts": jload(r["artifacts"], []),
        "result": jload(r["result"], {}),
        "success_criteria": jload(r["success_criteria"], {}),
        "verification_result": jload(r["verification_result"], {}),
        "retry_count": int(r["retry_count"] or 0),
        "retry_limit": int(r["retry_limit"] or 3),
        "time_limit_seconds": r["time_limit_seconds"],
        "risk_level": r["risk_level"],
        "correlation": jload(r["correlation"], {}),
        "created_by": r["created_by"],
        "tenant_id": r["tenant_id"],
        "audit_id": r["audit_id"],
        "error": r["error"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
        "started_at": r["started_at"],
        "completed_at": r["completed_at"],
        "user_id": r["user_id"] if "user_id" in r else None,
        "user_email": r["user_email"] if "user_email" in r else None,
    }


def _list_tasks_filtered(
    *,
    user_id: str | None = None,
    state: str | None = None,
    owner: str | None = None,
    tenant_id: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    clauses, params = [], []
    if user_id:
        clauses.append("user_id=?")
        params.append(user_id)
    if state:
        clauses.append("state=?")
        params.append(state)
    if owner:
        clauses.append("owner=?")
        params.append(owner)
    if tenant_id:
        clauses.append("tenant_id=?")
        params.append(tenant_id)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(limit)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM ecosystem_tasks {where} ORDER BY created_at DESC LIMIT ?", params
        ).fetchall()
    return [_task_row_to_dict(r) for r in rows]


def _get_task_row(task_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM ecosystem_tasks WHERE task_id=?", (task_id,)).fetchone()
    return _task_row_to_dict(r) if r else None


def _attach_user_to_task(task_id: str, user: User) -> None:
    """Set user_id / user_email on a freshly-submitted task row."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE ecosystem_tasks SET user_id=?, user_email=? WHERE task_id=?",
            (user.user_id, user.email, task_id),
        )
        conn.commit()


def _list_sources(
    *, state: str | None = None, category: str | None = None, limit: int = 200
) -> list[dict[str, Any]]:
    clauses, params = [], []
    if state:
        clauses.append("state=?")
        params.append(state)
    if category:
        clauses.append("category=?")
        params.append(category)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(limit)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM ecosystem_sources {where} ORDER BY first_seen_at DESC LIMIT ?", params
        ).fetchall()
    return [
        {
            "source_id": r["source_id"],
            "url": r["url"],
            "category": r["category"],
            "state": r["state"],
            "first_seen_at": r["first_seen_at"],
            "last_seen_at": r["last_seen_at"],
            "metadata": jload(r["metadata"], {}),
        }
        for r in rows
    ]


def _get_source(source_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        r = conn.execute(
            "SELECT * FROM ecosystem_sources WHERE source_id=?", (source_id,)
        ).fetchone()
    if not r:
        return None
    return {
        "source_id": r["source_id"],
        "url": r["url"],
        "category": r["category"],
        "state": r["state"],
        "first_seen_at": r["first_seen_at"],
        "last_seen_at": r["last_seen_at"],
        "metadata": jload(r["metadata"], {}),
    }


def _list_policies(limit: int = 200) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM ecosystem_source_policies ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [
        {
            "policy_id": r["policy_id"],
            "url_pattern": r["url_pattern"],
            "category": r["category"],
            "state": r["state"],
            "allowed_actions": jload(r["allowed_actions"], []),
            "source_weight": float(r["source_weight"] or 1.0),
            "expires_at": r["expires_at"],
            "created_by": r["created_by"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]


def _delete_policy(policy_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM ecosystem_source_policies WHERE policy_id=?", (policy_id,))
        conn.commit()
        return cur.rowcount > 0


def _delete_learned(item_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM ecosystem_learned_items WHERE item_id=?", (item_id,))
        conn.commit()
        return cur.rowcount > 0


def _list_governance_decisions(
    *, actor: str | None = None, operation: str | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    clauses, params = [], []
    if actor:
        # No actor column — but correlation / reason may reference. Match on reason prefix.
        clauses.append("reason LIKE ?")
        params.append(f"%{actor}%")
    if operation:
        clauses.append("action=?")
        params.append(operation)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(limit)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM ecosystem_governance_decisions {where} "
            "ORDER BY created_at DESC LIMIT ?",
            params,
        ).fetchall()
    return [
        {
            "decision_id": r["decision_id"],
            "action": r["action"],
            "risk_level": r["risk_level"],
            "allowed": bool(r["allowed"]),
            "budget_check_passed": bool(r["budget_check_passed"]),
            "requires_approval": bool(r["requires_approval"]),
            "reason": r["reason"],
            "budget_used": jload(r["budget_used"], {}),
            "remaining_budget": jload(r["remaining_budget"], {}),
            "correlation": jload(r["correlation"], {}),
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def _dep_row_to_dict(r: Any) -> dict[str, Any]:
    return {
        "deployment_id": r["deployment_id"],
        "resource_id": r["resource_id"],
        "commit_sha": r["commit_sha"],
        "branch": r["branch"],
        "version": r["version"],
        "status": r["status"],
        "started_by": r["started_by"],
        "correlation": jload(r["correlation"], {}),
        "started_at": r["started_at"],
        "finished_at": r["finished_at"],
        "log_url": r["log_url"],
        "rollback_of": r["rollback_of"],
        "notes": r["notes"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }
