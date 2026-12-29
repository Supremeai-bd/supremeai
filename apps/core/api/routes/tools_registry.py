import asyncio
from datetime import UTC, datetime
from typing import Literal

from core.security.authentication.rbac import get_current_admin
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from database.supabase_client import db

router = APIRouter(
    prefix="/api/v1/tools-registry",
    tags=["tools-registry"],
    dependencies=[Depends(get_current_admin)],
)


# Phase 0: live schema PK হলো `tool_id` (`id` কলাম নেই) — আগের `id`/`config_schema`
# payload প্রতিটা insert/update-এ PGRST204 দিত। Wire-format backward-compat: `id`
# এখনও alias হিসেবে গ্রহণ করা হয়, `config_schema` → `input_schema`।


class ToolCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    tool_id: str = Field(
        ...,
        validation_alias=AliasChoices("tool_id", "id"),
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z0-9_.:\-]+$",
    )
    name: str = Field(..., min_length=1, max_length=200)
    file_path: str | None = None
    category: str | None = None
    dependencies: list[str] = Field(default_factory=list)
    cost_per_call: float | None = Field(default=0.0, ge=0)
    description: str | None = None
    input_schema: dict | None = Field(
        default=None, validation_alias=AliasChoices("input_schema", "config_schema")
    )
    status: Literal["active", "disabled", "archived"] = "active"


class ToolUpdate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = None
    status: Literal["active", "disabled", "archived"] | None = None
    dependencies: list[str] | None = None
    cost_per_call: float | None = Field(default=None, ge=0)
    description: str | None = None
    input_schema: dict | None = Field(
        default=None, validation_alias=AliasChoices("input_schema", "config_schema")
    )


def _tools_table():
    """tools_registry is a Control-Plane table — route through the shared seam
    (dedicated CONTROL_PLANE_SUPABASE_URL when set, else service_role/primary)."""
    from core.services.config_errors import ConfigBackendUnavailable

    from database.control_plane_client import control_plane_handle

    try:
        return control_plane_handle(db).table("tools_registry")
    except ConfigBackendUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _with_status_mirrors(data: dict) -> dict:
    """Keep legacy `enabled`/`is_active` in sync with canonical `status`
    (the MCP control plane filters on `enabled !== false`)."""
    status = data.get("status")
    if status is not None:
        active = status == "active"
        data["enabled"] = active
        data["is_active"] = active
    return data


@router.get("/")
async def list_tools(
    category: str | None = None,
    status: Literal["active", "disabled", "archived"] = "active",
    limit: int = Query(default=50, le=200),
    offset: int = 0,
):
    if not db.client:
        raise HTTPException(status_code=503, detail="Database not configured")
    # AUDIT FIX (2026-11-13): sync-Supabase await bug (Issue #1473 pattern) —
    # the query builder must NOT be awaited; the deferred .execute() runs in a
    # worker thread instead.
    query = _tools_table().select("*").eq("status", status)
    if category:
        query = query.eq("category", category)
    res = await asyncio.to_thread(lambda: query.range(offset, offset + limit - 1).execute())
    return {"items": res.data or [], "total": len(res.data or [])}


@router.post("/")
async def create_tool(payload: ToolCreate):
    if not db.client:
        raise HTTPException(status_code=503, detail="Database not configured")
    data = _with_status_mirrors(payload.model_dump())
    res = await asyncio.to_thread(
        lambda: _tools_table().insert(data).execute()
    )
    return {"status": "success", "tool": res.data[0] if res.data else data}


@router.patch("/{tool_id}")
async def update_tool(tool_id: str, payload: ToolUpdate):
    if not db.client:
        raise HTTPException(status_code=503, detail="Database not configured")
    data = payload.model_dump(exclude_none=True)
    if not data:
        raise HTTPException(status_code=400, detail="No fields to update")
    data = _with_status_mirrors(data)
    data["updated_at"] = datetime.now(UTC).isoformat()
    res = await asyncio.to_thread(
        lambda: (
            _tools_table().update(data).eq("tool_id", tool_id).execute()
        )
    )
    if not res.data:
        raise HTTPException(status_code=404, detail="Tool not found")
    return {"status": "success", "tool": res.data[0]}


@router.delete("/{tool_id}")
async def delete_tool(tool_id: str):
    if not db.client:
        raise HTTPException(status_code=503, detail="Database not configured")
    await asyncio.to_thread(
        lambda: (
            _tools_table()
            .update(
                _with_status_mirrors(
                    {"status": "archived", "updated_at": datetime.now(UTC).isoformat()}
                )
            )
            .eq("tool_id", tool_id)
            .execute()
        )
    )
    return {"status": "success", "message": "Tool archived"}
