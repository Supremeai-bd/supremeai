"""core/api/routes/devices.py — device-session registry endpoints (T5 sync contract).

বাংলা (প্ল্যান §T5, owner runbook ধাপ ৩): Android APK bridge (supremeai-public,
OA-007)-এর monorepo দরজা। user-permission ভিত্তিক — unofficial API/scraping নয়।

* ``POST /api/v1/devices/register``            → pending_pairing + pairing code
* ``POST /api/v1/devices/{id}/confirm``        → ইউজার-নিশ্চিত pairing (active)
* ``POST /api/v1/devices/sync``                → ইভেন্ট-ব্যাচ (শুধু active device)
* ``GET  /api/v1/devices``                     → কলারের ডিভাইস-তালিকা (সৎ)
* ``GET  /api/v1/devices/{id}/events``         → সিঙ্ক-হওয়া ইভেন্ট (T4-পাঠপথ)

Storage unconfigured হলে সৎ 503 (hitl_admin-এর সেইম fail-closed প্যাটার্ন)।
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from core.security.authentication.rbac import get_current_user_token as verify_token_dependency
from core.services.devices.registry import (
    DeviceRegistryError,
    confirm_device,
    get_events,
    list_devices,
    record_sync,
    register_device,
)

router = APIRouter(prefix="/devices", tags=["Device Sessions (APK bridge)"])

logger = logging.getLogger(__name__)


def _get_db() -> Any:
    """Firestore client — fail-closed 503 (hitl_admin প্যাটার্ন; বানানো store নেই)।"""
    try:
        from core.services.storage.gcp_firestore import get_firestore_client

        return get_firestore_client()
    except Exception as exc:  # pragma: no cover - offline/degraded path
        logger.warning(f"[devices] firestore unavailable: {exc}")
        return None


class DeviceRegister(BaseModel):
    platform: str = Field(min_length=2, max_length=20)
    label: str = Field(default="", max_length=80)
    app_version: str = Field(default="", max_length=20)
    public_key: str = Field(default="", max_length=4000)


class DeviceConfirm(BaseModel):
    code: str = Field(min_length=6, max_length=6)


class SyncBatch(BaseModel):
    device_id: str = Field(min_length=6, max_length=64)
    events: list[dict[str, Any]] = Field(default_factory=list, max_length=50)


def _user_or_401(user: dict) -> str:
    user_id = user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    return str(user_id)


def _db_or_503() -> Any:
    db = _get_db()
    if db is None:
        raise HTTPException(status_code=503, detail="device registry unavailable (storage not configured)")
    return db


@router.post("/register")
async def register(body: DeviceRegister, user: dict = Depends(verify_token_dependency)) -> dict[str, Any]:
    """ডিভাইস নিবন্ধন → pending_pairing + pairing code (সৎ অবস্থা)।"""
    user_id = _user_or_401(user)
    try:
        return register_device(
            _db_or_503(),
            user_id,
            platform=body.platform,
            label=body.label,
            app_version=body.app_version,
            public_key=body.public_key,
        )
    except DeviceRegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{device_id}/confirm")
async def confirm(
    device_id: str, body: DeviceConfirm, user: dict = Depends(verify_token_dependency)
) -> dict[str, Any]:
    """ইউজার-নিশ্চিত pairing — সঠিক code ছাড়া ডিভাইস active হয় না।"""
    user_id = _user_or_401(user)
    try:
        return confirm_device(_db_or_503(), user_id, device_id, code=body.code)
    except DeviceRegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sync")
async def sync(body: SyncBatch, user: dict = Depends(verify_token_dependency)) -> dict[str, Any]:
    """APK bridge ইভেন্ট-ব্যাচ — শুধু active, owned device; চ্যানেল = apk_bridge সেট।"""
    user_id = _user_or_401(user)
    try:
        return record_sync(_db_or_503(), user_id, body.device_id, events=body.events)
    except DeviceRegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/")
async def devices(user: dict = Depends(verify_token_dependency)) -> list[dict[str, Any]]:
    """কলারের নিবন্ধিত ডিভাইস + সৎ status (pending_pairing/active)।"""
    user_id = _user_or_401(user)
    return list_devices(_db_or_503(), user_id)


@router.get("/{device_id}/events")
async def events(
    device_id: str,
    limit: int = Query(default=200, ge=1, le=200),
    user: dict = Depends(verify_token_dependency),
) -> list[dict[str, Any]]:
    """সিঙ্ক-হওয়া ইভেন্ট — T4 inbox aggregation-এর পাঠপথ।"""
    user_id = _user_or_401(user)
    try:
        return get_events(_db_or_503(), user_id, device_id, limit=limit)
    except DeviceRegistryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
