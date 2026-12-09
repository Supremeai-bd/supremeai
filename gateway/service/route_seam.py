"""Call-time access to ``gateway.service.app`` names for the route modules split out of app.py.

বাংলা মন্তব্য: app.py থেকে সরানো route-গুলো app-স্তরের নাম (``_verify_client_auth``, ``squad`` …)
call-time-এ app মডিউল থেকেই পড়ে — app.py-র ভেতরে কোড যে global lookup করত, হুবহু সেটাই।
ফলে ``monkeypatch.setattr(gateway.service.app, name, …)`` আগের মতো সরানো route-এ পৌঁছায়,
আর app.py-তে পরে সংজ্ঞায়িত নামও কাজ করে। মডিউল-স্কোপে app import নেই (import cycle নয়) —
একই নীতি ``chat_completion._seam``-এর।
"""
from __future__ import annotations

import sys
from typing import Any, Optional

from fastapi import HTTPException

_APP_MODULE = (__package__ + ".app") if __package__ else "gateway.service.app"


def seam(name: str):
    """Return ``gateway.service.app.<name>`` as it is right now (route modules load only via app.py)."""
    return getattr(sys.modules[_APP_MODULE], name)


async def authed_json_object(request: Any, x_supremeai_key: Optional[str], *, invalid_json: str, not_object: str) -> dict:
    """বাংলা মন্তব্য: POST রুটের অভিন্ন খোলস — client auth (401), valid JSON (400, ``invalid_json``),
    JSON object (400, ``not_object``)। auth app-এর ``_verify_client_auth`` seam দিয়েই (patch পৌঁছায়)।"""
    if not seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail=invalid_json)
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail=not_object)
    return body
