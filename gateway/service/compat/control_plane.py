"""control-plane overview, safety mode, HITL queue.

The Control Center's own three views: an overview assembled from live state (never a
fabricated SHA or a made-up diagnose), the persisted safety posture, and the HITL queue with
its resolve action. This module also owns _get_safety_mode / _set_safety_mode.

বাংলা: কন্ট্রোল-সেন্টারের overview, persisted safety mode ও HITL কিউ — এই মডিউলের নিজের seam।

5 routes, moved verbatim out of frontend_compat.py (#2079).

Patched globals this module reads, resolved in control_plane.py via the facade at call time:

    _fc._pending_hitl
    _fc.fe_hitl_approve
    _fc.fe_hitl_reject
    _fc.require_github_admin
    _fc.storage

Owned here, re-exported by the facade: _get_safety_mode, _set_safety_mode.
"""


from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request

from .seam import fc as _fc

router = APIRouter()


# ---- control-plane safety mode (persisted, frontend-compatible) ----
# The frontend Control Center only understands these three postures
# (see src/types/controlCenter.ts). The POST body uses `safetyMode`; the
# response exposes both `safetyMode` and legacy `mode` for compatibility.
_SAFETY_MODES = ("read-only", "dry-run-hitl", "operator-override")
_DEFAULT_SAFETY_MODE = "dry-run-hitl"


def _get_safety_mode() -> str:
    mode = _fc.storage.get_setting("control_plane_safety_mode", _DEFAULT_SAFETY_MODE)
    return mode if mode in _SAFETY_MODES else _DEFAULT_SAFETY_MODE


def _set_safety_mode(mode: str) -> str:
    if mode not in _SAFETY_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid safety mode. Allowed: {', '.join(_SAFETY_MODES)}",
        )
    _fc.storage.set_setting("control_plane_safety_mode", mode)
    return mode


@router.get("/api/admin/control-plane/overview", dependencies=[Depends(_fc.require_github_admin)])
async def cp_overview():
    pending_count = len([t for t in _fc._pending_hitl.values() if t.get("status") == "pending"])
    now_iso = datetime.now(timezone.utc).isoformat()
    # বাংলা মন্তব্য (#1046 root-fix): জাল হার্ডকোড SHA-ফলব্যাক নয় — SSOT-র সৎ রেজোলিউশন
    # (অজানা হলে খালি)। gateway ইমেজে core নেই, তাই gateway-মিরর (আগে এখানে 500 হত)।
    from ..release_info import resolve_commit

    git_sha = resolve_commit()
    return {
        "status": "ok",
        "safetyMode": _get_safety_mode(),
        "mcpEndpoint": "/api/mcp-tower",
        "backendGateway": "/api/v1",
        "pendingHitlCount": pending_count,
        # বাংলা: takeover/bridge-এর কোনো উৎস নেই — জাল 0 নয়, সৎ null (UI আগের মান রাখে)।
        "activeTakeoversCount": None,
        "unclaimedBridgeCount": None,
        "latestGithubCommit": {
            # বাংলা মন্তব্য (#1580): অজানা হলে খালি স্ট্রিং নয় — সৎ marker "unknown" ও স্পষ্ট
            # `provenanceMissing` flag, যাতে UI জাল/খালি SHA-কে আসল ভেবে না দেখায়।
            "sha": git_sha[:7] or "unknown",
            "provenanceMissing": not git_sha,
            "message": "SupremeAI Production Gateway Release",
            "author": "SupremeAI",
            "date": now_iso,
            "provenance": "live-gateway",
        },
        # বাংলা মন্তব্য: কোনো diagnose আসলে চলেনি — জাল "healthy" নয়, সৎ null (UI আগের মান রাখে)।
        "latestDiagnose": None,
        "data": {},
    }


@router.get("/api/admin/control-plane/safety-mode", dependencies=[Depends(_fc.require_github_admin)])
async def cp_safety_mode():
    mode = _get_safety_mode()
    return {"safetyMode": mode, "mode": mode, "status": "ok"}


@router.post("/api/admin/control-plane/safety-mode", dependencies=[Depends(_fc.require_github_admin)])
async def cp_safety_mode_set(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    requested = body.get("safetyMode") or body.get("mode")
    if requested not in _SAFETY_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid safety mode. Allowed: {', '.join(_SAFETY_MODES)}",
        )
    mode = _set_safety_mode(requested)
    return {"success": True, "safetyMode": mode, "mode": mode, "status": "ok"}


@router.get("/api/admin/control-plane/hitl", dependencies=[Depends(_fc.require_github_admin)])
async def cp_hitl():
    items = list(_fc._pending_hitl.values())
    return {"items": items, "tickets": items, "status": "ok"}


@router.post("/api/admin/control-plane/hitl/{hid}/resolve", dependencies=[Depends(_fc.require_github_admin)])
async def cp_hitl_resolve(hid: str, request: Request):
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    if not isinstance(body, dict) or body.get("decision") not in ("approved", "rejected"):
        raise HTTPException(status_code=400, detail="Explicit approved or rejected decision required")
    if body["decision"] == "approved":
        return await _fc.fe_hitl_approve(hid, request)
    return await _fc.fe_hitl_reject(hid, request)
