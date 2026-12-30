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


def _tower_approval_config() -> tuple[str, str]:
    import os

    base = (os.getenv("RENDER_MCP_URL") or os.getenv("MCP_TOWER_URL") or "").strip().rstrip("/")
    token = (os.getenv("MCP_ADMIN_KEY") or os.getenv("MCP_API_KEY") or "").strip()
    return base, token


async def _fetch_tower_approvals() -> list[dict]:
    """বাংলা মন্তব্য: MCP Tower-এর পেন্ডিং HITL রিকোয়েস্ট (`REQ-...`) Admin Dashboard-এ
    একই কিউতে দেখানোর জন্য ফেচ করে (fail-soft: Tower না পেলে খালি লিস্ট)।
    """
    base, token = _tower_approval_config()
    if not (base and token):
        return []
    import httpx

    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(f"{base}/approvals", headers={"Authorization": f"Bearer {token}"})
            if resp.status_code != 200:
                return []
            raw = resp.json()
    except Exception:
        return []

    rows = raw.get("pending") or raw.get("approvals") or raw.get("items") or (raw if isinstance(raw, list) else [])
    tickets: list[dict] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("id") or item.get("requestId") or "").strip()
        if not rid:
            continue
        tickets.append(
            {
                "id": rid,
                "service": "mcp-tower",
                "actionType": str(item.get("tool") or item.get("action") or "tower_approval"),
                "reason": str(item.get("reason") or item.get("summary") or item.get("description") or rid),
                "requestedBy": str(item.get("requestedBy") or item.get("actor") or item.get("clientId") or "mcp-agent"),
                "status": str(item.get("status") or "pending").lower(),
                "riskLevel": str(item.get("riskLevel") or item.get("risk") or "high").lower(),
                "blastRadius": str(item.get("target") or item.get("path") or "MCP Tower guarded action"),
                "dryRunDiff": str(item.get("summary") or ""),
                "createdAt": str(item.get("createdAt") or item.get("timestamp") or ""),
                "source": "mcp-tower",
            }
        )
    return tickets


async def _resolve_tower_approval(hid: str, decision: str, request: Request) -> dict:
    """বাংলা মন্তব্য: Admin Dashboard থেকে `REQ-...` Approve/Reject করলে সরাসরি
    MCP Tower-এর `/approvals/{hid}/{approve|reject}` এন্ডপয়েন্টে ফরওয়ার্ড করে।
    """
    base, token = _tower_approval_config()
    if not (base and token):
        raise HTTPException(status_code=503, detail="MCP Tower approval bridge not configured")
    import httpx

    action = "approve" if decision == "approved" else "reject"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    totp = (
        request.headers.get("x-mcp-step-up")
        or request.headers.get("x-mcp-totp")
        or request.headers.get("x-step-up-code")
        or ""
    ).strip()
    if totp:
        headers["x-mcp-step-up"] = totp
        headers["x-mcp-totp"] = totp
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(f"{base}/approvals/{hid}/{action}", headers=headers, json={"source": "admin-dashboard"})
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"MCP Tower unreachable: {type(exc).__name__}") from None
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text[:300])
    return {"id": hid, "status": decision, "source": "mcp-tower", "ok": True}


@router.get("/api/admin/control-plane/hitl", dependencies=[Depends(_fc.require_github_admin)])
async def cp_hitl():
    items = list(_fc._pending_hitl.values()) + await _fetch_tower_approvals()
    return {"items": items, "tickets": items, "status": "ok"}


@router.post("/api/admin/control-plane/hitl/{hid}/resolve", dependencies=[Depends(_fc.require_github_admin)])
async def cp_hitl_resolve(hid: str, request: Request):
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    if not isinstance(body, dict) or body.get("decision") not in ("approved", "rejected"):
        raise HTTPException(status_code=400, detail="Explicit approved or rejected decision required")
    if hid.startswith("REQ-") and hid not in _fc._pending_hitl:
        return await _resolve_tower_approval(hid, body["decision"], request)
    if body["decision"] == "approved":
        return await _fc.fe_hitl_approve(hid, request)
    return await _fc.fe_hitl_reject(hid, request)
