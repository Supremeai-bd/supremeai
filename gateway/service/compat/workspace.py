"""user workspace: knowledge, webhooks, keys, billing, research, share, browser.

The per-user workspace surface and everything adjacent to it: knowledge documents, webhooks,
API keys, billing wallet/summary/history/add-funds, deep research, conversation sharing,
browser automation, terminal, agent-swarm stream, avatar analysis, the speech registration
block and the LLM-gateway latency route. User-scoped routes resolve the caller through
_require_uid and never touch storage outside _user_store_call.

বাংলা: ব্যবহারকারীর workspace-এর সব কিছু এক মডিউলে; uid resolve ও store-কল seam দিয়ে হয়।

34 routes, moved verbatim out of frontend_compat.py (#2079).

Patched globals this module reads, resolved in workspace.py via the facade at call time:

    _fc._now
    _fc._require_uid
    _fc._user_store_call
    _fc.storage

Owned here, re-exported by the facade: _not_on_this_service.
"""


from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request

from .seam import fc as _fc

router = APIRouter()


def _not_on_this_service(feature: str) -> HTTPException:
    """এক শেয়ার্ড সৎ-501: আগে এই রুটগুলো কাজ না করেই {"status":"ok"}/খালি ডেটা দিত (জাল সাফল্য)।"""
    return HTTPException(status_code=501, detail=f"{feature} is not implemented on this service.")


@router.get("/api/user/knowledge")
async def fe_knowledge_list(request: Request):
    uid = _fc._require_uid(request)
    return {"documents": _fc._user_store_call(_fc.storage.list_user_store, "user_knowledge", uid)}


@router.post("/api/user/knowledge")
async def fe_knowledge_add(request: Request):
    uid = _fc._require_uid(request)
    body = await request.json()
    did = f"d_{uuid.uuid4().hex[:8]}"
    rec = {**body, "id": did, "created": _fc._now()}
    _fc._user_store_call(_fc.storage.save_user_store_record, "user_knowledge", uid, did, rec)
    return {"document": rec}


@router.delete("/api/user/knowledge/{did}")
async def fe_knowledge_delete(did: str, request: Request):
    uid = _fc._require_uid(request)
    _fc._user_store_call(_fc.storage.delete_user_store_record, "user_knowledge", uid, did)
    return {"status": "ok"}


@router.post("/api/v1/knowledge/seed")
async def fe_knowledge_seed(request: Request):
    uid = _fc._require_uid(request)
    body = await request.json()
    items = body if isinstance(body, list) else [body]
    records = []
    for it in items:
        if not isinstance(it, dict):
            raise HTTPException(status_code=422, detail="Invalid knowledge record")
        did = it.get("id") or f"d_{uuid.uuid4().hex[:8]}"
        if not isinstance(did, str):
            raise HTTPException(status_code=422, detail="Invalid knowledge record id")
        records.append((did, {**it, "id": did, "created": _fc._now()}))
    _fc._user_store_call(_fc.storage.save_user_store_records, "user_knowledge", uid, records)
    return {"status": "ok", "count": len(items)}


@router.post("/api/v1/knowledge/ask-scribe")
async def fe_ask_scribe(request: Request):
    raise _not_on_this_service("Knowledge scribe")


@router.get("/api/v1/graph/skills")
async def fe_graph_skills():
    raise _not_on_this_service("Skill graph")


@router.get("/api/v1/graph/path")
async def fe_graph_path(start_skill: str = "", end_skill: str = ""):
    return {"path": [], "start": start_skill, "end": end_skill}


# ---- webhooks ----
@router.get("/api/user/webhooks")
async def fe_webhooks_list(request: Request):
    uid = _fc._require_uid(request)
    return {"webhooks": _fc._user_store_call(_fc.storage.list_user_store, "user_webhooks", uid)}


@router.post("/api/user/webhooks")
async def fe_webhook_create(request: Request):
    uid = _fc._require_uid(request)
    body = await request.json()
    wid = f"w_{uuid.uuid4().hex[:8]}"
    rec = {**body, "id": wid, "created": _fc._now()}
    _fc._user_store_call(_fc.storage.save_user_store_record, "user_webhooks", uid, wid, rec)
    return {"webhook": rec}


@router.delete("/api/user/webhooks/{wid}")
async def fe_webhook_delete(wid: str, request: Request):
    uid = _fc._require_uid(request)
    _fc._user_store_call(_fc.storage.delete_user_store_record, "user_webhooks", uid, wid)
    return {"status": "ok"}


@router.post("/api/user/webhooks/{wid}/test")
async def fe_webhook_test(wid: str, request: Request):
    _fc._require_uid(request)
    raise HTTPException(status_code=503, detail="Webhook delivery testing is not configured on this gateway.")


# ---- api keys ----
@router.get("/api/api-keys")
async def fe_apikeys_list(request: Request):
    uid = _fc._require_uid(request)
    return {"keys": _fc._user_store_call(_fc.storage.list_user_store, "user_api_keys", uid)}


@router.post("/api/api-keys/create")
async def fe_apikey_create(request: Request):
    uid = _fc._require_uid(request)
    body = await request.json()
    kid = f"k_{uuid.uuid4().hex[:8]}"
    rec = {**body, "id": kid, "key": f"sk-{uuid.uuid4().hex}", "created": _fc._now()}
    _fc._user_store_call(_fc.storage.save_user_store_record, "user_api_keys", uid, kid, rec)
    return {"key": rec}


# ---- billing ----
@router.get("/api/billing/wallet")
async def fe_billing_wallet(request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    uid = studio_data.account_id(request)
    return await studio_data.wallet(uid)


@router.get("/api/billing/summary")
async def fe_billing_summary(request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    uid = studio_data.account_id(request)
    w = await studio_data.wallet(uid)
    return {"wallet": w, "status": "ok"}


@router.get("/api/billing/history")
async def fe_billing_history(request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    uid = studio_data.account_id(request)
    return await studio_data.invoices(uid)


@router.post("/api/billing/add-funds")
async def fe_billing_add_funds(request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    studio_data.account_id(request)
    raise HTTPException(
        status_code=503,
        detail="Payment checkout is not configured on this gateway.",
    )


# ---- research/share ----
@router.post("/api/research/deep")
async def fe_research_deep():
    raise HTTPException(status_code=503, detail="Deep research is not configured on this gateway.")


@router.get("/api/research/history")
async def fe_research_history():
    return []


@router.get("/api/research/{rid}")
async def fe_research_get(rid: str):
    raise HTTPException(status_code=404, detail="Research session not found.")


@router.post("/api/share/generate")
async def fe_share_generate():
    raise HTTPException(status_code=503, detail="Conversation sharing is not configured on this gateway.")


@router.get("/api/share/{sid}")
async def fe_share_get(sid: str):
    raise HTTPException(status_code=404, detail="Shared conversation not found.")


# ---- browser automation ----
@router.post("/api/browser/automation/sessions")
async def fe_browser_session():
    raise HTTPException(status_code=503, detail="Browser automation is not configured on this gateway.")


@router.post("/api/browser/automation/actions")
async def fe_browser_action():
    raise HTTPException(status_code=503, detail="Browser automation is not configured on this gateway.")


@router.post("/api/browser/automation/pause")
async def fe_browser_pause():
    raise HTTPException(status_code=503, detail="Browser automation is not configured on this gateway.")


@router.post("/api/browser/automation/resume")
async def fe_browser_resume():
    raise HTTPException(status_code=503, detail="Browser automation is not configured on this gateway.")


@router.get("/api/workspace/browser-proxy")
async def fe_browser_proxy():
    raise HTTPException(status_code=503, detail="Browser proxy is not configured on this gateway.")


@router.post("/api/workspace/terminal")
async def fe_terminal():
    raise HTTPException(status_code=503, detail="Workspace terminal is not configured on this gateway.")


@router.get("/api/agent-swarm/stream")
async def fe_agent_swarm_stream():
    raise _not_on_this_service("Agent swarm stream")


# ---- avatar/tts/transcribe ----
@router.post("/api/avatar/analyze-face")
async def fe_avatar_analyze(request: Request):
    raise _not_on_this_service("Face analysis")


# Speech (TTS + STT) lives in frontend_compat_speech; registered here so the
# route order is exactly what it was before the split.
try:
    from ..frontend_compat_speech import fe_transcribe, fe_tts_edge
except ImportError:
    try:
        from gateway.service.frontend_compat_speech import fe_transcribe, fe_tts_edge  # type: ignore[no-redef]
    except ImportError:
        from service.frontend_compat_speech import fe_transcribe, fe_tts_edge  # type: ignore[no-redef]

router.post("/api/tts/edge")(fe_tts_edge)
router.post("/api/tts")(fe_tts_edge)
router.post("/api/transcribe")(fe_transcribe)


# ---- llm gateway ----
@router.get("/api/llm-gateway/latency")
async def fe_llm_latency():  # আসল লাইভ প্রোব edge-এ (edgeUtilityRoutes); এখানে খালি তালিকা + "ok" দিত
    raise _not_on_this_service("LLM gateway latency")
