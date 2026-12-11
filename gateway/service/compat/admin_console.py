"""admin console — routes of the frontend-compat router (#2079 D2 split).

বাংলা মন্তব্য: ``gateway/service/frontend_compat.py`` থেকে **হুবহু** সরানো হয়েছে —
কোনো path, response, guard বা ক্রম বদলায়নি। ফ্যাসাড মডিউলগুলো মূল ক্রমেই
transplant করে, তাই ``fc.router.routes`` আগের ১০২টি route object-ই (একই ক্রমে) থাকে।

seam চুক্তি: রক্ষিত গ্লোবাল (``_pending_hitl``, ``_gh``, ``require_github_admin`` …)
প্রতিটি পড়া ``_fc`` দিয়ে **call-time**-এ ফ্যাসাড থেকে হয় — তাই
``monkeypatch.setattr(frontend_compat, "_gh", …)`` আগের মতোই এখানে পৌঁছায়।
এই মডিউল ``frontend_compat`` import করে না (cycle নেই) — ``_fc`` lazy proxy।
"""
from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Depends, HTTPException, Request

from .seam import fc as _fc

router = APIRouter()


@router.post("/api/admin/auth/verify")
async def fe_admin_auth_verify(request: Request):
    body = await request.json()
    passkey = str(body.get("passkey") or "").strip()
    # বাংলা (নিরাপত্তা): আগে হার্ডকোড "admin" ও "njel.com.bd"-ও verified:true পেত — যে কেউ জানলেই পাস।
    # এখন শুধু কনফিগার করা গোপন কী, constant-time তুলনা; কিছু কনফিগার না থাকলে সৎ 503 (edge-এর মতো)।
    expected_keys = [
        k for k in (
            os.getenv("ADMIN_PASSKEY", "").strip(),
            os.getenv("SUPREMEAI_ADMIN_LOGIN_PASSWORD", "").strip(),
            os.getenv("MCP_ADMIN_KEY", "").strip(),
        ) if k
    ]
    if not expected_keys:
        raise HTTPException(status_code=503, detail="Admin access is not configured on this service.")
    verified = bool(passkey) and any(
        hmac.compare_digest(passkey.encode(), key.encode()) for key in expected_keys
    )
    return {"verified": verified, "status": "ok"}


@router.get("/api/admin/config", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_config():
    raise _fc._not_on_this_service("Admin config")


@router.get("/api/admin/overview", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_overview():
    raise _fc._not_on_this_service("Admin overview")


@router.get("/api/admin/audit", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_audit():  # আসল অডিট edge-এ (Supabase audit_logs); এখানে খালি-কিন্তু-লাইভ ছিল
    raise _fc._not_on_this_service("Admin audit log")


@router.get("/api/admin/security", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_security():
    raise _fc._not_on_this_service("Blocked-IP list")


@router.post("/api/admin/security/block-ip", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_block_ip(request: Request):  # আগে কিছু ব্লক না করেই 200 — জাল সাফল্য
    raise _fc._not_on_this_service("Blocking an IP")


@router.get("/api/admin/swarm", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_swarm():
    raise _fc._not_on_this_service("Agent swarm workers")


@router.get("/api/admin/queue", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_queue():
    raise _fc._not_on_this_service("Task queue")


@router.delete("/api/admin/queue/completed", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_queue_clear():
    raise _fc._not_on_this_service("Clearing completed queue jobs")


@router.post("/api/admin/queue/flush-dlq", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_queue_flush():
    raise _fc._not_on_this_service("Flushing the dead-letter queue")


@router.get("/api/admin/providers", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_providers():  # আসল তালিকা edge-এর ভল্ট থেকে
    raise _fc._not_on_this_service("Provider list")


@router.post("/api/admin/providers", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_providers_create(request: Request):
    raise _fc._not_on_this_service("Creating providers")


@router.post("/api/admin/providers/priority", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_providers_priority(request: Request):
    raise _fc._not_on_this_service("Provider priority")


@router.post("/api/admin/providers/probe", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_providers_probe(request: Request):
    raise _fc._not_on_this_service("Provider probe")


@router.post("/api/admin/providers/probe-all", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_providers_probe_all():
    # বাংলা: আগে কিছু প্রোব না করেই ৪টি প্রোভাইডার "active" + বানানো latency (42/55/28/85ms) দিত।
    # আসল ব্যাচ-প্রোব edge-এ (adminRealDataRoutes, ভল্টের কী দিয়ে)।
    raise _fc._not_on_this_service("Provider probe-all")
