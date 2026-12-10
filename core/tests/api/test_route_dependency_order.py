"""core/tests/api/test_route_dependency_order.py — অডিট ২০২৬-১২-০৯ (P1-৪)।

বাংলা: FastAPI ডিপেন্ডেন্সি রিজলভ করে **সিগনেচারের ক্রমে**। তাই
``db: AsyncSession = Depends(get_db_session), _admin=Depends(require_admin_token)``
লিখলে ডেটাবেস পাওয়ার চেষ্টা আগে হয় — DB ডাউন থাকলে **unauthenticated** কল
৪০৩/৪০১-এর বদলে ৫০৩ পায়। ফলে অননুমোদিত ব্যক্তি বুঝে ফেলেন ইনফ্রা ডাউন কি না
(তথ্য-ফাঁস), আর সঠিক auth-স্ট্যাটাস কোডও হারায়। Auth bypass নয়, কিন্তু ভুল
failure-mode — আর সেটাই লুকিয়ে থাকে কারণ DB ঠিক থাকলে সব ঠিকই চলে।

অডিটে ৩০টি রুট পাওয়া গিয়েছিল (missions ১১, agent_breeding ৮, billing_api ৪,
plugins ৩, evolution ২, selector_healing ২)। এই ফাইল দুটি স্তরে পাহারা দেয়:

1. **স্তর ১ (চুক্তি, দ্রুত):** পুরো `core/api/routes/` AST-স্ক্যান — কোনো রুটে
   DB-dependency auth-dependency-র আগে থাকলে ব্যর্থ।
2. **স্তর ২ (আচরণ, বিশ্বাসযোগ্য):** একটি ছোট FastAPI অ্যাপে দুটি বাস্তব রুট
   বানিয়ে দেখানো হয় DB-ডাউন অবস্থায় "auth আগে" সত্যিই ৪০৩ দেয়, "DB আগে" ৫০৩।
   অর্থাৎ ১ম স্তরের নিয়মটাই সঠিক লক্ষ্য তা প্রমাণিত, অনুমান নয়।
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

ROUTES_DIR = Path(__file__).resolve().parents[2] / "api" / "routes"

#: DB-সেশন-দানকারী dependency-র নাম (রেপোতে ব্যবহৃত সবগুলো)।
DB_DEPENDENCIES = {
    "get_db",
    "get_db_session",
    "get_session",
    "get_async_session",
    "get_database",
    "db",
}

#: auth-সংশ্লিষ্ট dependency চেনার প্যাটার্ন।
AUTH_PATTERN = re.compile(
    r"(current_user|require_|auth|token|principal|admin|verify|jwt|user_dep|get_user)",
    re.IGNORECASE,
)


def _dep_target(call: ast.AST) -> str | None:
    """``Depends(get_db_session)`` / ``Depends(mod.fn)`` → ``get_db_session``/``fn``।"""
    if not isinstance(call, ast.Call):
        return None
    inner = call.args[0] if call.args else None
    if isinstance(inner, ast.Name):
        return inner.id
    if isinstance(inner, ast.Attribute):
        return inner.attr
    return None


def _dependency_order(func: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[str, str]]:
    """ফাংশনের (প্যারামিটার, dependency) জোড়া — সিগনেচারের ক্রমে।"""
    args = func.args
    defaults: dict[str, ast.AST] = {}
    for arg, default in zip(args.args[len(args.args) - len(args.defaults) :], args.defaults, strict=True):
        defaults[arg.arg] = default
    for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        if default is not None:
            defaults[arg.arg] = default
    ordered: list[tuple[str, str]] = []
    for param in list(args.args) + list(args.kwonlyargs):
        target = _dep_target(defaults.get(param.arg))  # type: ignore[arg-type]
        if target:
            ordered.append((param.arg, target))
    return ordered


def _offending_routes() -> list[str]:
    offenders: list[str] = []
    for path in sorted(ROUTES_DIR.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):  # pragma: no cover - অসম্ভাব্য
            continue
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            order = _dependency_order(func)
            db_at = [i for i, (_, dep) in enumerate(order) if dep in DB_DEPENDENCIES]
            auth_at = [
                i
                for i, (_, dep) in enumerate(order)
                if dep not in DB_DEPENDENCIES and AUTH_PATTERN.search(dep)
            ]
            if db_at and auth_at and min(db_at) < min(auth_at):
                offenders.append(
                    f"{path.relative_to(ROUTES_DIR.parents[2])}:{func.lineno} {func.name}() "
                    f"→ {[dep for _, dep in order]}"
                )
    return offenders


def test_no_route_resolves_db_before_auth():
    """কোনো रাউটে DB-dependency auth-এর আগে থাকতে পারবে না (অডিটে ছিল ৩০টি)।"""
    offenders = _offending_routes()
    assert not offenders, (
        "DB dependency auth dependency-র আগে — DB ডাউন থাকলে unauthenticated কল "
        "৫০৩ পাবে (তথ্য-ফাঁস)। auth প্যারামিটার আগে নিন:\n  " + "\n  ".join(offenders)
    )


# ── স্তর ২: আচরণগত প্রমাণ ────────────────────────────────────────────────────


@pytest.fixture()
def probe_client() -> TestClient:
    """দুটি রুট: একটি পুরনো (DB আগে), একটি ঠিক করা (auth আগে)।"""
    app = FastAPI()

    async def get_db_session():
        raise HTTPException(status_code=503, detail="database unavailable")

    async def require_admin_token():
        raise HTTPException(status_code=403, detail="admin only")

    @app.get("/db-first")
    async def db_first(
        db=Depends(get_db_session),  # noqa: ARG001 — ক্রমই পরীক্ষার বিষয়
        _admin=Depends(require_admin_token),
    ):
        return {}

    @app.get("/auth-first")
    async def auth_first(
        _admin=Depends(require_admin_token),
        db=Depends(get_db_session),  # noqa: ARG001
    ):
        return {}

    return TestClient(app)


def test_db_first_leaks_outage_to_unauthenticated_callers(probe_client):
    """প্রমাণ (নেতিবাচক): DB আগে থাকলে unauthenticated কল ৫০৩ পায় — মূল ত্রুটি।"""
    response = probe_client.get("/db-first")
    assert response.status_code == 503
    assert "database" in response.json()["detail"]


def test_auth_first_rejects_before_touching_the_database(probe_client):
    """প্রমাণ (ইতিবাচক): auth আগে থাকলে সঠিক ৪০৩, DB কখনো ছোঁয়া হয় না।"""
    response = probe_client.get("/auth-first")
    assert response.status_code == 403
    assert "database" not in response.json()["detail"]
