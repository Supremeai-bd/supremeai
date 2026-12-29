from core.monitoring.logging_config import logger
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.dependencies import get_current_admin

# #1656: typed payloads replacing bare dict — schema corruption prevention.
# Rejects unknown fields (Pydantic default) + validates value constraints.


class ConfigUpdatePayload(BaseModel):
    """Payload for POST /system/config."""

    model_config = {"extra": "forbid"}  # #1656: reject unknown fields

    key: str = Field(..., min_length=1, max_length=255, description="Config key to update")
    value: str | int | float | bool | list | dict = Field(..., description="Config value")


class FlagsUpdatePayload(BaseModel):
    """Payload for POST /system/flags."""

    model_config = {"extra": "forbid"}

    flag: str = Field(..., min_length=1, max_length=100, description="Feature flag name")
    enabled: bool = Field(
        ..., strict=True, description="Flag state — strict bool (no string coercion)"
    )


class DeployGateTogglePayload(BaseModel):
    """Payload for POST /system/deploy-gate."""

    model_config = {"extra": "forbid"}

    locked: bool = Field(..., description="Whether the deploy gate is locked")
    reason: str | None = Field(default=None, max_length=500, description="Optional lock reason")


router = APIRouter(
    prefix="",
    tags=["Command Center"],
    dependencies=[Depends(get_current_admin)],
)


@router.get("/system/config")
# Issue #1665: these handlers return static/aggregated data with no
# await — plain `def` routes (FastAPI runs them in the threadpool)
# instead of `async def` coroutines that never await. HTTP contract
# unchanged; only the event-loop scheduling semantics are corrected.

def get_config():
    return []


@router.post("/system/config")
async def update_config(payload: ConfigUpdatePayload):
    # বাংলা (Dynamic Audit crack 2): আগে {"message": "updated"} ফেরত দিত অথচ কোনো
    # লেখা হতো না — fake-success। এখন আসল পথ: registry validation (unknown key →
    # 422 fail-closed) → ConfigService.set_config (version bump + config_audit)।
    # Backend unavailable → সৎ 503, কখনো ভুয়া success নয়।
    from core.api.routes.config_routes import db as _config_db
    from core.services.config_errors import (
        ConfigBackendUnavailable,
        ConfigWriteError,
        UnknownConfigKey,
    )
    from core.services.config_service import ConfigService

    try:
        validated = ConfigService.validate_for_write(payload.key, payload.value)
    except UnknownConfigKey as exc:
        raise HTTPException(status_code=422, detail="Unknown configuration key") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid configuration value") from exc
    try:
        await ConfigService.set_config(
            payload.key,
            validated,
            actor="commandcenter",
            writer=_config_db.set_config,
        )
    except ConfigBackendUnavailable as exc:
        logger.warning("commandcenter config write unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Configuration backend unavailable") from exc
    except ConfigWriteError as exc:
        logger.error("commandcenter config write failed: %s", exc)
        raise HTTPException(status_code=502, detail="Configuration write failed") from exc
    return {"status": "success", "key": payload.key, "value": validated}


@router.get("/system/flags")
def get_flags():
    # বাংলা (Dynamic Audit crack 2): আগে [] stub — এখন feature_flags টেবিলের
    # আসল তালিকা (endpoints_flags-এর shared reader দিয়ে)।
    from core.api.routes.admin_dashboard.endpoints_flags import (
        _flags_table,
        _require_db,
        _row_to_flag,
    )

    db = _require_db()
    rows = _flags_table(db).select("*").execute().data or []
    return [_row_to_flag(row) for row in rows]


@router.post("/system/flags")
def update_flags(payload: FlagsUpdatePayload):
    # বাংলা (Dynamic Audit crack 2): আগে fake "updated" — এখন config_flag_set
    # RPC-তে আসল upsert + audit (feature_flags-এর shared writer)।
    from core.api.routes.admin_dashboard.endpoints_flags import upsert_feature_flag

    return upsert_feature_flag(
        {"name": payload.flag, "enabled": payload.enabled}, actor="commandcenter"
    )


@router.get("/system/workspaces")
def get_workspaces():
    return []


@router.get("/system/backups")
def get_backups():
    return []


@router.post("/system/backups")
def create_backup():
    return {"message": "backup created"}


@router.post("/system/backups/{backup_id}/restore")
def restore_backup(backup_id: str):
    return {"message": "restore initiated"}


@router.get("/system/deploy-gate")
def get_deploy_gate():
    return {"status": "UNLOCKED"}


@router.post("/system/deploy-gate")
def toggle_deploy_gate(payload: DeployGateTogglePayload):
    return {"message": "updated"}
