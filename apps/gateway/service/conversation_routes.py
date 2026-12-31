"""Conversation CRUD + message routes — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request

from .route_seam import authed_json_object
from .route_seam import seam as _seam

logger = logging.getLogger("supremeai.gateway")
router = APIRouter()


def _authed_user_id(request: Request, x_supremeai_key: Optional[str]) -> str:
    """বাংলা মন্তব্য: client auth (401) তারপর caller-এর user id — conversation পড়ার রুটগুলোর অভিন্ন শুরু।"""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")
    return _seam("_extract_user_id")(request)


async def _authed_json_body(request: Request, x_supremeai_key: Optional[str]) -> dict:
    """বাংলা মন্তব্য: conversation লেখার রুটগুলোর খোলস (auth 401 → JSON 400 → object 400)।"""
    return await authed_json_object(
        request, x_supremeai_key, invalid_json="Invalid JSON payload", not_object="Invalid request body"
    )


# ── Conversation Carry-over & Chat History Endpoints ─────────────────────────

@router.get("/api/v1/chat/conversations")
@router.get("/v1/chat/conversations")
@router.get("/api/v1/conversations")
@router.get("/api/v1/conversations/")
@router.get("/v1/conversations")
@router.get("/v1/conversations/")
async def get_conversations(
    request: Request,
    limit: int = 50,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """List recent conversation sessions for the current user."""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")
    user_id = _seam("_extract_user_id")(request)
    convs = _seam("list_conversations")(user_id=user_id, limit=limit) if _seam("list_conversations") else []
    return {"status": "ok", "conversations": convs, "count": len(convs)}


@router.get("/api/v1/chat/conversations/{conversation_id}")
@router.get("/v1/chat/conversations/{conversation_id}")
@router.get("/api/v1/conversations/{conversation_id}")
@router.get("/v1/conversations/{conversation_id}")
async def get_conversation_details(
    conversation_id: str,
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Retrieve full message history for a conversation session."""
    user_id = _authed_user_id(request, x_supremeai_key)
    conv = _seam("get_conversation")(conversation_id, user_id=user_id) if _seam("get_conversation") else None
    if not conv:
        # বাংলা মন্তব্য (#1840): conversation_id echo বন্ধ — ফিক্সড 404 চুক্তি; id লগে
        logger.info(f"[chat] conversation not found: {conversation_id} (user={user_id})")
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


@router.post("/api/v1/chat/conversations")
@router.post("/v1/chat/conversations")
@router.post("/api/v1/conversations")
@router.post("/api/v1/conversations/")
@router.post("/v1/conversations")
@router.post("/v1/conversations/")
async def create_or_update_conversation(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Create or update conversation metadata."""
    body = await _authed_json_body(request, x_supremeai_key)

    conv_id = str(body.get("id") or body.get("conversation_id") or f"conv-{uuid.uuid4().hex[:12]}").strip()
    title = body.get("title")
    metadata = body.get("metadata")
    user_id = _seam("_extract_user_id")(request)

    if not _seam("save_conversation"):
        raise HTTPException(status_code=503, detail="Conversation storage unavailable")
    try:
        res = _seam("save_conversation")(conv_id, user_id=user_id, title=title, metadata=metadata)
    except PermissionError:
        raise HTTPException(status_code=403, detail="Conversation access denied")
    return {"status": "ok", "conversation": res}


@router.patch("/api/v1/chat/conversations/{conversation_id}")
@router.patch("/v1/chat/conversations/{conversation_id}")
@router.patch("/api/v1/conversations/{conversation_id}")
@router.patch("/v1/conversations/{conversation_id}")
async def update_conversation(
    conversation_id: str,
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Partial update of conversation metadata (title/metadata).

    বাংলা মন্তব্য (#3238, live browser audit 2027-01-01): Studio frontend-এর
    ``conversationService.renameConversation`` প্রতি chat session-এ
    ``PATCH /api/v1/conversations/{id}`` পাঠায় ({title}) — gateway-তে এই
    method-টা ছিল না বলে প্রতিবার 405 যেত এবং AI-generated title/rename নীরবে
    ব্যর্থ হত। POST upsert-এর একই ``save_conversation`` seam reuse (Rule 8
    DRY) — নতুন storage path নয়। id শুধু path থেকে আসে (body-র id override
    নয়); title/metadata দুটোই অনুপস্থিত হলে 422।
    """
    body = await _authed_json_body(request, x_supremeai_key)
    title = body.get("title")
    metadata = body.get("metadata")
    if title is None and metadata is None:
        raise HTTPException(status_code=422, detail="Provide title or metadata to update")

    if not _seam("save_conversation"):
        raise HTTPException(status_code=503, detail="Conversation storage unavailable")
    user_id = _seam("_extract_user_id")(request)
    try:
        res = _seam("save_conversation")(
            conversation_id, user_id=user_id, title=title, metadata=metadata
        )
    except PermissionError:
        raise HTTPException(status_code=403, detail="Conversation access denied")
    return {"status": "ok", "conversation": res}


@router.delete("/api/v1/chat/conversations/{conversation_id}")
@router.delete("/v1/chat/conversations/{conversation_id}")
@router.delete("/api/v1/conversations/{conversation_id}")
@router.delete("/v1/conversations/{conversation_id}")
async def delete_conversation_endpoint(
    conversation_id: str,
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Delete a conversation session and all its messages."""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")
    user_id = _seam("_extract_user_id")(request)
    ok = _seam("delete_conversation")(conversation_id, user_id=user_id) if _seam("delete_conversation") else False
    return {"status": "deleted" if ok else "not_found", "id": conversation_id}


@router.get("/api/v1/conversations/{conversation_id}/messages")
@router.get("/v1/conversations/{conversation_id}/messages")
@router.get("/api/v1/chat/conversations/{conversation_id}/messages")
@router.get("/v1/chat/conversations/{conversation_id}/messages")
async def list_conversation_messages(
    conversation_id: str,
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """List ordered messages for a conversation (user-scoped)."""
    user_id = _authed_user_id(request, x_supremeai_key)
    conv = _seam("get_conversation")(conversation_id, user_id=user_id) if _seam("get_conversation") else None
    if not conv:
        # বাংলা মন্তব্য (#1840): conversation_id echo বন্ধ — ফিক্সড 404 চুক্তি; id লগে
        logger.info(f"[chat] conversation not found: {conversation_id} (user={user_id})")
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"status": "ok", "conversation_id": conversation_id, "messages": conv.get("messages", []), "count": conv.get("message_count", 0)}


@router.post("/api/v1/conversations/{conversation_id}/messages")
@router.post("/v1/conversations/{conversation_id}/messages")
@router.post("/api/v1/chat/conversations/{conversation_id}/messages")
@router.post("/v1/chat/conversations/{conversation_id}/messages")
async def append_conversation_message(
    conversation_id: str,
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Append a message to a user-owned conversation (per-user scoped)."""
    body = await _authed_json_body(request, x_supremeai_key)
    role = str(body.get("role") or "user")
    content = body.get("content")
    if content is None or not str(content).strip():
        raise HTTPException(status_code=400, detail="Message content is required")
    user_id = _seam("_extract_user_id")(request)
    conv = _seam("get_conversation")(conversation_id, user_id=user_id) if _seam("get_conversation") else None
    if not conv:
        # বাংলা মন্তব্য (#1840): conversation_id echo বন্ধ — ফিক্সড 404 চুক্তি; id লগে
        logger.info(f"[chat] conversation not found: {conversation_id} (user={user_id})")
        raise HTTPException(status_code=404, detail="Conversation not found")
    try:
        msg = _seam("add_message")(conversation_id, role, str(content), user_id=user_id) if _seam("add_message") else {"id": "", "conversation_id": conversation_id, "role": role, "content": str(content)}
    except PermissionError as exc:
        # বাংলা মন্তব্য: conversation-ownership contract literal whitelist (issue #1840)।
        raise HTTPException(
            status_code=403,
            detail=_seam("_contract_detail")(exc, _seam("_CONVERSATION_ACCESS_ALLOWED"), "Conversation access denied"),
        ) from exc
    return {"status": "ok", "message": msg}
