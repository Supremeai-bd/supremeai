"""health, platform config, MCP-tower reboot.

Liveness, platform config, and the two MCP-tower reboot surfaces that answer an honest 503
because remote reboot is not configured on this gateway.

বাংলা: হেলথ/প্ল্যাটফর্ম-কনফিগ আর reboot — reboot কখনো জাল সফলতা দেয় না, ৫০৩ দেয়।

4 routes, moved verbatim out of frontend_compat.py (#2079).

Patched globals this module reads, resolved in platform.py via the facade at call time:

    _fc.require_github_admin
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
