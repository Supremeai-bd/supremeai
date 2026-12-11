"""customer CRUD — routes of the frontend-compat router (#2079 D2 split).

বাংলা মন্তব্য: ``gateway/service/frontend_compat.py`` থেকে **হুবহু** সরানো হয়েছে —
কোনো path, response, guard বা ক্রম বদলায়নি। ফ্যাসাড মডিউলগুলো মূল ক্রমেই
transplant করে, তাই ``fc.router.routes`` আগের ১০২টি route object-ই (একই ক্রমে) থাকে।

seam চুক্তি: রক্ষিত গ্লোবাল (``_pending_hitl``, ``_gh``, ``require_github_admin`` …)
প্রতিটি পড়া ``_fc`` দিয়ে **call-time**-এ ফ্যাসাড থেকে হয় — তাই
``monkeypatch.setattr(frontend_compat, "_gh", …)`` আগের মতোই এখানে পৌঁছায়।
এই মডিউল ``frontend_compat`` import করে না (cycle নেই) — ``_fc`` lazy proxy।
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from .seam import fc as _fc

router = APIRouter()


@router.get("/api/customers", dependencies=[Depends(_fc.require_github_admin)])
async def fe_customers_list():
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    return {"customers": await studio_data.customers()}


@router.get("/api/customers/{cid}", dependencies=[Depends(_fc.require_github_admin)])
async def fe_customer_get(cid: str):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    rows = await studio_data.customers(cid)
    if not rows:
        return JSONResponse(status_code=404, content={"error": "not found"})
    return {"customer": rows[0]}


@router.post("/api/customers", dependencies=[Depends(_fc.require_github_admin)])
async def fe_customer_create(request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    body = await request.json()
    fields = studio_data.CustomerFields.model_validate(body)
    return {"customer": await studio_data.create_customer(fields)}


@router.patch("/api/customers/{cid}", dependencies=[Depends(_fc.require_github_admin)])
async def fe_customer_update(cid: str, request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    body = await request.json()
    return {"customer": await studio_data.update_customer(cid, body)}


@router.put("/api/customers/{cid}", dependencies=[Depends(_fc.require_github_admin)])
async def fe_customer_put(cid: str, request: Request):
    return await fe_customer_update(cid, request)


@router.delete("/api/customers/{cid}", dependencies=[Depends(_fc.require_github_admin)])
async def fe_customer_delete(cid: str):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    await studio_data.delete_customer(cid)
    return {"status": "ok"}


@router.post("/api/admin/customers", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_customers_create(request: Request):
    return await fe_customer_create(request)


@router.get("/api/admin/customers", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_customers_list():
    return await fe_customers_list()
