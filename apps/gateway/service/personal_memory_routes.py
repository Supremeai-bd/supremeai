"""Personal memory consent routes (/api/v1/personal-memory) — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool

from .route_seam import seam as _seam

logger = logging.getLogger("supremeai.gateway")
router = APIRouter()




PERSONAL_MEMORY_POLICY = {
    "version": "personal-memory-v1",
    "purpose": "Save selected preferences from new chat messages for personalization; not for shared knowledge or model training.",
    "scope": "Name, role, preferred language, response style and tech stack; automatic extraction may be inaccurate or capture unintended text.",
    "processing": "Enabled memories may be included in prompts sent to the selected model provider. Old conversations and connected AI memories are not imported by this feature.",
    "retention": "Stored locally until deleted or the local database is lost; disabling stops use and new saves but retains existing entries. Backups and legacy/cloud data are not deleted by this feature.",
    "controls": "Inspect and delete individual or all entries here. Do not put secrets or sensitive information in chat.",
}


class PersonalMemoryConsentRequest(BaseModel):
    enabled: StrictBool
    policy_version: Optional[str] = None


@router.get("/api/v1/personal-memory")
async def personal_memory_get(request: Request):
    user_id = _seam("_extract_registered_user_id")(request)
    if not _seam("get_personal_memory_state"):
        raise HTTPException(status_code=503, detail="Personal memory storage unavailable")
    try:
        state = await asyncio.to_thread(_seam("get_personal_memory_state"), user_id, include_disabled=True)
    except Exception as exc:
        logger.warning("Personal memory read failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Personal memory storage unavailable")
    state["policy"] = PERSONAL_MEMORY_POLICY
    return JSONResponse(content=state, headers={"Cache-Control": "no-store"})


@router.put("/api/v1/personal-memory/consent")
async def personal_memory_consent(request: Request, payload: PersonalMemoryConsentRequest):
    user_id = _seam("_extract_registered_user_id")(request)
    if payload.enabled and payload.policy_version != PERSONAL_MEMORY_POLICY["version"]:
        raise HTTPException(status_code=400, detail="Review and acknowledge the current personal memory policy")
    if not _seam("set_personal_memory_consent"):
        raise HTTPException(status_code=503, detail="Personal memory storage unavailable")
    try:
        state = await asyncio.to_thread(_seam("set_personal_memory_consent"), user_id, payload.enabled)
    except Exception as exc:
        logger.warning("Personal memory consent failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Personal memory storage unavailable")
    # Disabling stops use and new writes; it does not delete retained memories.
    return JSONResponse(content=state, headers={"Cache-Control": "no-store"})


@router.delete("/api/v1/personal-memory")
async def personal_memory_delete(request: Request, key: Optional[str] = None):
    user_id = _seam("_extract_registered_user_id")(request)
    if not _seam("clear_personal_memory"):
        raise HTTPException(status_code=503, detail="Personal memory storage unavailable")
    try:
        deleted = await asyncio.to_thread(_seam("clear_personal_memory"), user_id, key)
    except ValueError:
        raise HTTPException(status_code=400, detail="Unknown personal memory key")
    except Exception as exc:
        logger.warning("Personal memory delete failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Personal memory storage unavailable")
    return JSONResponse(content={"deleted": deleted}, headers={"Cache-Control": "no-store"})
