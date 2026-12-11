"""health, platform config, MCP-tower reboot — routes of the frontend-compat router (#2079 D2 split).

বাংলা মন্তব্য: ``gateway/service/frontend_compat.py`` থেকে **হুবহু** সরানো হয়েছে —
কোনো path, response, guard বা ক্রম বদলায়নি। ফ্যাসাড মডিউলগুলো মূল ক্রমেই
transplant করে, তাই ``fc.router.routes`` আগের ১০২টি route object-ই (একই ক্রমে) থাকে।

seam চুক্তি: রক্ষিত গ্লোবাল (``_pending_hitl``, ``_gh``, ``require_github_admin`` …)
প্রতিটি পড়া ``_fc`` দিয়ে **call-time**-এ ফ্যাসাড থেকে হয় — তাই
``monkeypatch.setattr(frontend_compat, "_gh", …)`` আগের মতোই এখানে পৌঁছায়।
এই মডিউল ``frontend_compat`` import করে না (cycle নেই) — ``_fc`` lazy proxy।
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from .seam import fc as _fc

router = APIRouter()


@router.get("/api/health")
async def fe_health():
    return {"status": "ok", "service": "supremeai-api", "app": "SupremeAI Studio"}


@router.get("/api/platform/config")
async def fe_platform_config():
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    config, _, _ = await studio_data.platform_state()
    return config


@router.post("/api/mcp-tower/reboot", dependencies=[Depends(_fc.require_github_admin)])
async def fe_mcp_reboot():
    raise HTTPException(status_code=503, detail="Remote service reboot is not configured on this gateway.")


@router.post("/api/mcp-tower/reboot-all", dependencies=[Depends(_fc.require_github_admin)])
async def fe_mcp_reboot_all():
    raise HTTPException(status_code=503, detail="Remote service reboot is not configured on this gateway.")
