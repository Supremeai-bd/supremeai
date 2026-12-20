"""Shared APIRouter for the admin_dashboard package (#2538 Phase 2.2 / #2472).

বাংলা মন্তব্য: `router`-কে আলাদা `_router.py`-এ রাখার ফলে ১৯টি `endpoints_*.py`
সাবমডিউল আর `__init__.py` ব্যাক-ইমপোর্ট করে না — ২০-মডিউলের import cycle ভেঙে যায়।
"""
from __future__ import annotations

import sys as _sys

from fastapi import APIRouter, Depends

from core.api.routes.admin_auth import admin_rate_limit, require_admin_token

_sys.modules.setdefault("api.routes.admin_dashboard._router", _sys.modules[__name__])
_sys.modules.setdefault("core.api.routes.admin_dashboard._router", _sys.modules[__name__])

router = APIRouter(
    prefix="/admin-api",
    tags=["admin-dashboard"],
    dependencies=[Depends(require_admin_token), Depends(admin_rate_limit)],
)
