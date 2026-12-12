"""customer CRUD.

Customer records for the studio dashboard — list, get, create, update, put, delete, and the
two admin aliases — every one behind require_github_admin, backed by studio_data.

বাংলা: ক্রেতা-রেকর্ডের CRUD; প্রতিটি রুট admin-guard-এর পেছনে, ডেটা studio_data থেকে।

8 routes, moved verbatim out of frontend_compat.py (#2079).

Patched globals this module reads, resolved in customers.py via the facade at call time:

    _fc.require_github_admin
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
