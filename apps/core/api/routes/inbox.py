"""core/api/routes/inbox.py — Universal Inbox aggregation endpoints (T4).

বাংলা (প্ল্যান §৩): "All Conversations" ট্যাবের ব্যাকএন্ড — দুইটি সৎ endpoint:

* ``GET /inbox/channels``      — মাল্টি-চ্যানেল registry (বাস্তব config-presence
  থেকে স্ট্যাটাস; apk_bridge = personal channels-এর সত্য দরজা OA-007);
* ``GET /inbox/conversations`` — conversation aggregation projection। আজ
  ai_chat channel-এর storage আছে (ai_memory projection — /conversations/ রুটের
  সেইম store, import-করা — কোনো কপি নয়); telegram/email threads এখনো store
  হয় না — ফলে সৎ ``storage_coverage`` ফিল্ড বলে দেয় কোন চ্যানেল আসলেই
  aggregate হয়। Adapter-side thread persistence = T4-পরবর্তী ধাপ।

Auth: /conversations/-এর মতোই ``verify_token_dependency`` (ইউজার-স্কোপড)।
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from api.routes.conversations import (
    DEFAULT_CONVERSATIONS_LIMIT,
    MAX_CONVERSATIONS_LIMIT,
    _get_vector_store,
    verify_token_dependency,
)
from core.services.inbox.registry import channels_with_storage, summarize

router = APIRouter(prefix="/inbox", tags=["Universal Inbox"])


@router.get("/channels")
async def list_inbox_channels(user: dict = Depends(verify_token_dependency)) -> dict[str, Any]:
    """সব চ্যানেল + সৎ স্ট্যাটাস (configured/not_configured/apk_bridge)।"""
    return summarize()


@router.get("/conversations")
async def list_inbox_conversations(
    limit: int = Query(
        default=DEFAULT_CONVERSATIONS_LIMIT,
        ge=1,
        le=MAX_CONVERSATIONS_LIMIT,
        description="Maximum conversations to return (recent-first).",
    ),
    user: dict = Depends(verify_token_dependency),
) -> dict[str, Any]:
    """চ্যানেল-ট্যাগ করা conversation aggregation — সৎ storage-coverage সহ।"""
    user_id = user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")

    vector_store = _get_vector_store()
    coverage = channels_with_storage()
    conversations: list[dict[str, Any]] = []
    if vector_store is not None:
        sessions = await vector_store.list_conversation_sessions(user_id=str(user_id), limit=limit)
        conversations = [
            {
                "id": session["session_id"],
                "channel": "ai_chat",
                "title": None,
                "created_at": session.get("created_at") or "",
                "updated_at": session.get("updated_at") or "",
                "message_count": len(session.get("exchanges") or []),
            }
            for session in sessions
        ]

    return {
        "storage_coverage": coverage,
        "conversations": conversations,
        "note": (
            "Only channels listed in storage_coverage contribute threads today; "
            "adapter-side thread persistence (telegram/email) is the next inbox step."
        ),
    }
