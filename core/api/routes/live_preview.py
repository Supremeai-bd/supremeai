"""Live Preview API — the missing "real preview" half of code answers.

বাংলা মন্তব্য
==============
আগে AI কোড দিলে শুধু ফাইল-লিস্ট/zip পাওয়া যেত — চালিয়ে দেখা যেত না।
এই রাউটার তিনটি জিনিস দেয়:

1. ``POST /api/v1/preview``            (auth) — ফাইল-প্রজেক্ট → চালু প্রিভিউ
2. ``POST /api/v1/preview/from-artifact`` (auth) — সংরক্ষিত artifact → প্রিভিউ
3. ``GET  /api/v1/preview/p/{id}``     (capability token) — iframe-এ রেন্ডার
   + ``GET /api/v1/preview/p/{id}/studio`` — মিনি-IDE (code ↕ live)
   + ``GET  /api/v1/preview/p/{id}/download.zip`` — সব ফাইল এক zip-এ
৪. ``GET/DELETE /api/v1/preview``      (auth) — নিজের প্রিভিউ তালিকা/মুছে ফেলা

Security
--------
* ইউজার-কোড সার্ভারে চলে না — শুধু টেক্সট বান্ডল হয় (``core/services/live_preview.py``)।
* প্রিভিউ পেজ শুধু opaque token দিয়ে খোলে (iframe auth হেডার পাঠাতে পারে না);
  token অনুমানযোগ্য নয় (128-bit), TTL-সীমিত, ``no-store``।
* CSP: ``sandbox`` + নিজের origin থেকে স্ক্রিপ্ট; ইমেজ/স্টাইল/ফন্ট/API-কল
  https-এ অনুমোদিত; ``frame-ancestors`` কেবল আমাদের নিজের ফ্রন্টএন্ড।
"""

from __future__ import annotations

import asyncio
import io
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, field_validator

from api.dependencies import get_current_user_token
from core.api.routes.preview_build import (
    _build_and_store,
    _content_to_bytes,
    _meta,
    _owner,
)
from core.api.routes.preview_headers import _preview_headers, _sandbox_csp
from core.api.routes.preview_schemas import (
    ArtifactPreviewIn,
    PreviewBuildIn,
    PreviewFileIn,
    PreviewMetaOut,
)
from core.monitoring.logging_config import logger
from core.services.live_preview import (
    PreviewBuildError,
    PreviewFile,
    build_preview,
    render_error_page,
)
from core.services.live_preview_store import live_preview_store

router = APIRouter(prefix="/api/v1/preview", tags=["Live Preview"])

# বাংলা: পাবলিক (capability-token) রাউট আলাদা ফাইলে — ফাইল-বাজেট; একই
# প্রিফিক্সে include করি যাতে URL অপরিবর্তিত থাকে।
from core.api.routes import preview_public as _preview_public  # noqa: E402

router.include_router(_preview_public.router)

# ── routes (auth) ───────────────────────────────────────────────────────


@router.post("", response_model=PreviewMetaOut)
async def create_preview(
    payload: PreviewBuildIn,
    request: Request,
    user: dict = Depends(get_current_user_token),
) -> PreviewMetaOut:
    """ফাইল-প্রজেক্ট থেকে রান-যোগ্য প্রিভিউ বানাও।"""
    return _build_and_store(payload, user, request)


@router.post("/from-artifact", response_model=PreviewMetaOut)
async def create_preview_from_artifact(
    payload: ArtifactPreviewIn,
    request: Request,
    user: dict = Depends(get_current_user_token),
) -> PreviewMetaOut:
    """স্টুডিও/চ্যাটে সংরক্ষিত artifact-কে সরাসরি প্রিভিউ করো।

    বাংলা: artifact-এর ``content`` যদি ইতিমধ্যে সম্পূর্ণ HTML হয় → সেটাই সার্ভ হয়;
    নাহলে React/JSX ধরে নিয়ে ``src/App.tsx`` হিসেবে প্রিভিউ-প্রজেক্টে ঢোকানো হয়।
    """
    import asyncio

    from database.supabase_client import get_db

    owner = _owner(user)
    db = get_db()
    try:
        res = await asyncio.to_thread(
            lambda: (
                db.client.table("artifacts")
                .select("id, user_id, title, artifact_type, content")
                .eq("id", payload.artifact_id)
                .execute()
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Artifact preview lookup failed: %s", exc)
        raise HTTPException(status_code=502, detail="Could not load the artifact.") from exc
    if not res.data:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    row = res.data[0]
    if owner and row.get("user_id") != owner:
        raise HTTPException(status_code=403, detail="You do not own this artifact.")

    content = row.get("content") or ""
    artifact_type = (row.get("artifact_type") or "code").lower()

    is_static_html = artifact_type in ("html", "svg") or content.lstrip().lower().startswith(
        ("<!doctype html", "<html")
    )
    if is_static_html:
        # সম্পূর্ণ HTML → entity-ই entry; কোনো JS injection দরকার নেই
        payload_out = PreviewBuildIn(
            files=[PreviewFileIn(path="index.html", content=content)],
            title=payload.title or str(row.get("title") or "Artifact"),
        )
        return _build_and_store(payload_out, user, request)
    else:
        files = [
            PreviewFile(
                path="index.html",
                content='<!DOCTYPE html><html><head><meta charset="utf-8" />'
                "<title>Preview</title></head><body><div id=\"root\"></div></body></html>",
            ),
            PreviewFile(
                path="src/main.tsx",
                content=(
                    "import React from 'react';\n"
                    "import { createRoot } from 'react-dom/client';\n"
                    "import App from './App';\n"
                    "createRoot(document.getElementById('root')!).render(<React.StrictMode><App /></React.StrictMode>);\n"
                ),
            ),
            PreviewFile(path="src/App.tsx", content=content),
        ]
    payload_out = PreviewBuildIn(
        files=[
            PreviewFileIn(path=f.path, content=f.content if isinstance(f.content, str) else "")
            for f in files
        ],
        title=payload.title or str(row.get("title") or "Artifact"),
    )
    return _build_and_store(payload_out, user, request)


@router.get("", response_model=list[PreviewMetaOut])
async def list_previews(
    request: Request,
    user: dict = Depends(get_current_user_token),
) -> list[PreviewMetaOut]:
    owner = _owner(user) or ""
    items: list[dict] = live_preview_store.list_for(owner)
    base = str(request.base_url).rstrip("/")
    out: list[PreviewMetaOut] = []
    for m in items:
        pid = m["preview_id"]
        out.append(
            PreviewMetaOut(
                **m,
                url=f"{base}/api/v1/preview/p/{pid}",
                studio_url=f"{base}/api/v1/preview/p/{pid}/studio",
                download_url=f"{base}/api/v1/preview/p/{pid}/download.zip",
            )
        )
    return out


@router.delete("/{preview_id}")
async def delete_preview(
    preview_id: str,
    user: dict = Depends(get_current_user_token),
) -> dict[str, str]:
    if not live_preview_store.delete(preview_id, owner=_owner(user)):
        raise HTTPException(status_code=404, detail="Preview not found.")
    return {"status": "deleted", "preview_id": preview_id}


# ── demo gallery (public, no user data) ─────────────────────────────────


@router.get("/demo", include_in_schema=False)
async def list_demo_previews() -> list[dict[str, str]]:
    """Built-in runnable demos — auth ছাড়াই (read-only, PII নেই)।

    বাংলা: ইচ্ছাকৃতভাবে ``/preview/demo``-তে (collectors-এর সাথে একই prefix-এ) —
    যাতে public-path ম্যাচিং কোথাও prefix-boundary ছাড়া ``startswith`` হলেও
    সামঞ্জস্যপূর্ণ থাকে, এবং exempt-prefix-এর তালিকা ছোট থাকে।
    """
    from core.services.preview_demos import list_demos

    return list_demos()


@router.get("/demo/{slug}", include_in_schema=False)
async def render_demo(slug: str) -> Response:
    """একটি ডেমো-প্রজেক্ট বিল্ড করে সরাসরি সার্ভ করি (স্টোরে কিছু থাকে না)।"""
    from core.services.preview_demos import DEMOS, build_demo

    if slug not in DEMOS:
        raise HTTPException(status_code=404, detail="Unknown demo.")
    try:
        _, built, _ = build_demo(slug)
    except PreviewBuildError as exc:  # pragma: no cover - demos are built from tested code
        logger.warning("Demo preview build failed (%s): %s", slug, exc)
        return HTMLResponse(
            render_error_page("This demo could not be built."),
            status_code=500,
            headers={"Cache-Control": "no-store"},
        )
    return HTMLResponse(content=built.html, headers=_preview_headers())


# ── routes (public-by-capability) ───────────────────────────────────────
