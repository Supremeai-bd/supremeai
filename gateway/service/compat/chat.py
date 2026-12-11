"""chat entry points — routes of the frontend-compat router (#2079 D2 split).

বাংলা মন্তব্য: ``gateway/service/frontend_compat.py`` থেকে **হুবহু** সরানো হয়েছে —
কোনো path, response, guard বা ক্রম বদলায়নি। ফ্যাসাড মডিউলগুলো মূল ক্রমেই
transplant করে, তাই ``fc.router.routes`` আগের ১০২টি route object-ই (একই ক্রমে) থাকে।

seam চুক্তি: রক্ষিত গ্লোবাল (``_pending_hitl``, ``_gh``, ``require_github_admin`` …)
প্রতিটি পড়া ``_fc`` দিয়ে **call-time**-এ ফ্যাসাড থেকে হয় — তাই
``monkeypatch.setattr(frontend_compat, "_gh", …)`` আগের মতোই এখানে পৌঁছায়।
এই মডিউল ``frontend_compat`` import করে না (cycle নেই) — ``_fc`` lazy proxy।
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
