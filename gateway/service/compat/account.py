"""account security, mock endpoint, projects — routes of the frontend-compat router (#2079 D2 split).

বাংলা মন্তব্য: ``gateway/service/frontend_compat.py`` থেকে **হুবহু** সরানো হয়েছে —
কোনো path, response, guard বা ক্রম বদলায়নি। ফ্যাসাড মডিউলগুলো মূল ক্রমেই
transplant করে, তাই ``fc.router.routes`` আগের ১০২টি route object-ই (একই ক্রমে) থাকে।

seam চুক্তি: রক্ষিত গ্লোবাল (``_pending_hitl``, ``_gh``, ``require_github_admin`` …)
প্রতিটি পড়া ``_fc`` দিয়ে **call-time**-এ ফ্যাসাড থেকে হয় — তাই
``monkeypatch.setattr(frontend_compat, "_gh", …)`` আগের মতোই এখানে পৌঁছায়।
এই মডিউল ``frontend_compat`` import করে না (cycle নেই) — ``_fc`` lazy proxy।
"""
from __future__ import annotations

import os
import time
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .seam import fc as _fc

router = APIRouter()


@router.post("/api/auth/verify-2fa")
async def fe_verify_2fa(request: Request):
    try:
        body = await request.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        return JSONResponse(status_code=400, content={"verified": False, "error": "Expected a JSON object"})
    method = body.get("method", "totp")
    # বাংলা মন্তব্য (#1650): অজানা/biometric method-কে valid TOTP দিয়েও downgrade নয়।
    if method != "totp":
        return JSONResponse(
            status_code=501 if method == "biometric" else 400,
            content={"verified": False, "error": "Biometric verification is not supported on this endpoint. Use the dedicated passkey flow." if method == "biometric" else "Unsupported verification method"},
        )

    try:
        from ..admin_auth import check_totp
    except ImportError:
        try:
            from service.admin_auth import check_totp
        except ImportError:
            from gateway.service.admin_auth import check_totp

    code = str(body.get("token") or body.get("otp") or "").strip()
    secret = (
        os.getenv("SUPREMEAI_ADMIN_TOTP_SECRET")
        or os.getenv("ADMIN_TOTP_SECRET")
    )
    if not secret:
        return JSONResponse(
            status_code=503,
            content={"verified": False, "error": "Two-factor verification secret is not configured on gateway."}
        )
    if not code or not check_totp(code, secret):
        return JSONResponse(
            status_code=401,
            content={"verified": False, "error": "Invalid 2-Step Verification code. Please enter the current 6-digit Authenticator code."}
        )
    now_ms = int(time.time() * 1000)
    trusted_until = (now_ms + (7 * 86400 * 1000)) if body.get("trustFor7Days") else None
    return {
        "verified": True,
        "status": "ok",
        "trustedUntil": trusted_until,
        "message": "TOTP verified successfully",
    }


@router.get("/api/mock")
async def fe_mock():
    return {"status": "mock", "data": {}}



_projects_store = {}


@router.get("/api/v1/projects")
async def fe_projects_list(request: Request):
    uid = _fc._require_uid(request)
    return {"projects": _fc._user_store_call(_fc.storage.list_user_store, "user_projects", uid)}


@router.post("/api/v1/projects")
async def fe_projects_create(request: Request):
    uid = _fc._require_uid(request)
    body = await request.json()
    pid = f"p_{uuid.uuid4().hex[:8]}"
    rec = {**body, "id": pid, "created": _fc._now()}
    _fc._user_store_call(_fc.storage.save_user_store_record, "user_projects", uid, pid, rec)
    return {"project": rec}


@router.delete("/api/v1/projects/{pid}")
async def fe_projects_delete(pid: str, request: Request):
    uid = _fc._require_uid(request)
    _fc._user_store_call(_fc.storage.delete_user_store_record, "user_projects", uid, pid)
    return {"status": "ok"}
