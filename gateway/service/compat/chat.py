"""chat entry points.

The two chat paths the dashboard calls: an honest 501 that points at /v1/chat/completions
instead of faking a reply, plus title generation.

বাংলা: চ্যাট এখানে জাল উত্তর দেয় না — আসল রুটের দিকে ঠেলে দেয়; শিরোনামও এখানেই।

2 routes, moved verbatim out of frontend_compat.py (#2079).

Patched globals this module reads, resolved in chat.py via the facade at call time:

    _fc._not_on_this_service
"""


from __future__ import annotations

from fastapi import APIRouter, Request

from .seam import fc as _fc

router = APIRouter()


@router.post("/api/chat")
async def fe_chat(request: Request):  # আসল চ্যাট /v1/chat/completions-এ; আগে খালি text + "ok" দিত
    raise _fc._not_on_this_service("Chat (use /v1/chat/completions)")


@router.post("/api/chat/title")
async def fe_chat_title(request: Request):
    body = await request.json()
    msgs = body.get("messages", [])
    text = ""
    if msgs:
        text = str(msgs[-1].get("content", ""))[:40]
    return {"title": text or "New Chat"}
