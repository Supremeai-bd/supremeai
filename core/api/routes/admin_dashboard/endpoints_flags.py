"""Feature-flag endpoints
(GET/POST /admin-api/feature-flags, PUT /admin-api/feature-flags/{flag_id}).

Issue #1818 bug-3 fix: these endpoints used to serve a hardcoded in-process
list of fake flags (``new_chat_ui`` / ``rag_v2`` / ``dark_mode``) whose names
no runtime code path ever read, and whose mutations died with the process.
They are now backed by the REAL Supabase ``feature_flags`` table (bootstrapped
in database/supabase_client.py) and expose the SAME canonical ``feature_name``
keys the runtime checker (core/feature_flags.py) reads — so an admin toggle
survives restart and actually affects runtime gating (the write path also
resets the runtime flag cache).

Phase 0 (control-plane hardening): payloads are Pydantic-validated (rollout
0-100, bounded allowed_users), every write goes through the atomic
``public.config_flag_set`` RPC (upsert + ``config_audit`` row with the admin
actor), and flags are addressed by ``feature_name`` — the live table has no
numeric ``id`` column, so the old ``PUT /feature-flags/{numeric id}`` could
never match a row.
"""

from typing import Any

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError, field_validator

from api.routes.admin_auth import require_admin_token
from api.routes.admin_dashboard import router
from core.feature_flags import RUNTIME_FLAG_NAMES, feature_flags
from core.monitoring.logging_config import logger
from core.services.config_errors import ConfigBackendUnavailable, ConfigWriteError

_FLAG_NAME_PATTERN = r"^[a-z0-9][a-z0-9_.\-]{0,99}$"


class FlagUpsert(BaseModel):
    name: str = Field(..., pattern=_FLAG_NAME_PATTERN)
    enabled: bool = False
    rollout: int = Field(default=100, ge=0, le=100)
    allowed_users: list[str] | None = Field(default=None, max_length=1000)
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name", mode="before")
    @classmethod
    def _strip(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v


class FlagUpdate(BaseModel):
    enabled: bool | None = None
    rollout: int | None = Field(default=None, ge=0, le=100)
    allowed_users: list[str] | None = Field(default=None, max_length=1000)
    description: str | None = Field(default=None, max_length=500)


def _actor_from(admin: Any) -> str:
    if isinstance(admin, dict):
        for field in ("email", "sub", "uid", "user_id"):
            if admin.get(field):
                return str(admin[field])
    return "admin"


def _require_db():
    """Resolve the Supabase wrapper — honest 503 when unavailable.

    The old fake endpoints always returned 200 with fabricated data; this
    surface must never lie about persistence capability.
    """
    from database.supabase_client import db

    if not db:
        raise HTTPException(
            status_code=503,
            detail=(
                "Supabase client unavailable — feature flags cannot be read or "
                "persisted (env tier keeps runtime gating working; admin "
                "management requires the DB)."
            ),
        )
    return db


def _flags_table(db):
    """feature_flags lives in the Control-Plane DB — route via the shared seam
    (dedicated CONTROL_PLANE_SUPABASE_URL when set, else service_role/primary)."""
    from database.control_plane_client import control_plane_handle

    try:
        return control_plane_handle(db).table("feature_flags")
    except ConfigBackendUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _row_to_flag(row: dict) -> dict:
    return {
        # feature_name IS the primary key (no numeric id column in prod).
        "id": row.get("feature_name"),
        "name": row.get("feature_name"),
        "description": row.get("description") or "",
        "enabled": bool(row.get("enabled", False)),
        "rollout": row.get("rollout_percentage", 100),
        "allowed_users": row.get("allowed_users") or [],
        "updated_at": row.get("updated_at"),
        "updated_by": row.get("updated_by"),
        "environment": "production",
        "source": "db",
    }


def _persist_flag(db, name: str, actor: str, **fields) -> dict:
    try:
        row = db.set_feature_flag(name, actor=actor, **fields)
    except ConfigBackendUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ConfigWriteError as exc:
        logger.warning(f"[feature-flags] write failed for '{name}': {exc}")
        raise HTTPException(status_code=503, detail=f"feature_flags write failed: {exc}") from exc
    # Runtime reads through the (cached) checker — drop this worker's cache so
    # the toggle is immediate here; other workers converge within the TTL.
    feature_flags.reset_cache()
    return row or {"feature_name": name}


@router.get("/feature-flags")
def get_feature_flags():
    """List flags from the real table.

    Canonical runtime flag names that have no DB row yet are surfaced as
    disabled defaults (``source: 'default'``) so the admin UI always shows
    the full toggle set the runtime actually reads.
    """
    db = _require_db()
    try:
        res = _flags_table(db).select("*").execute()
    except Exception as exc:
        logger.warning(f"[feature-flags] table read failed: {exc}")
        raise HTTPException(
            status_code=503, detail=f"feature_flags table unreachable: {exc}"
        ) from exc
    rows = {r.get("feature_name"): r for r in (res.data or [])}
    flags: list[dict] = []
    for name in sorted(set(rows) | set(RUNTIME_FLAG_NAMES)):
        row = rows.get(name)
        if row:
            flags.append(_row_to_flag(row))
        else:
            flags.append(
                {
                    "id": None,
                    "name": name,
                    "description": "Runtime premium flag (no DB row yet — toggle to persist)",
                    "enabled": False,
                    "rollout": 0,
                    "environment": "production",
                    "source": "default",
                }
            )
    return {"flags": flags}


def upsert_feature_flag(payload: dict | FlagUpsert, *, actor: str) -> dict:
    """Shared upsert used by the route and the /api/v1/admin alias."""
    if not isinstance(payload, FlagUpsert):
        try:
            payload = FlagUpsert.model_validate(payload or {})
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors(include_url=False)) from exc
    db = _require_db()
    row = _persist_flag(
        db,
        payload.name,
        actor,
        enabled=payload.enabled,
        rollout=payload.rollout,
        allowed_users=payload.allowed_users,
        description=payload.description,
    )
    return {
        "status": "success",
        "flag": {
            "name": payload.name,
            "enabled": bool(row.get("enabled", payload.enabled)),
            "rollout": row.get("rollout_percentage", payload.rollout),
        },
    }


# CI FIX: frontend hooks.ts calls POST /admin-api/feature-flags to create
# new flags. POST is an idempotent upsert matched by feature_name.
@router.post("/feature-flags")
def create_feature_flag(payload: dict, admin: Any = Depends(require_admin_token)):
    """Create or update a flag row (upsert on feature_name) — persisted + audited."""
    return upsert_feature_flag(payload, actor=_actor_from(admin))


@router.put("/feature-flags/{flag_id}")
def update_feature_flag(
    flag_id: str, payload: FlagUpdate, admin: Any = Depends(require_admin_token)
):
    """Update an EXISTING flag addressed by feature_name — persisted + audited."""
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(status_code=422, detail="No updatable fields provided")
    db = _require_db()
    try:
        existing = (
            _flags_table(db)
            .select("feature_name")
            .eq("feature_name", flag_id)
            .execute()
        )
    except Exception as exc:
        logger.warning(f"[feature-flags] lookup failed for '{flag_id}': {exc}")
        raise HTTPException(status_code=503, detail=f"feature_flags lookup failed: {exc}") from exc
    if not existing.data:
        raise HTTPException(status_code=404, detail="Flag not found")
    if "allowed_users" in fields and fields["allowed_users"] is None:
        fields["allowed_users"] = []  # explicit null → clear the allow-list
    row = _persist_flag(db, flag_id, _actor_from(admin), **fields)
    return {"status": "success", "flag": _row_to_flag(row)}
