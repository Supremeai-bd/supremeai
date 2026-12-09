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

import io
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, field_validator

from api.dependencies import get_current_user_token
from core.monitoring.logging_config import logger
from core.services.live_preview import (
    PreviewBuildError,
    PreviewFile,
    build_preview,
    render_error_page,
)
from core.services.live_preview_store import live_preview_store

router = APIRouter(prefix="/api/v1/preview", tags=["Live Preview"])

# ── Schemas ─────────────────────────────────────────────────────────────


class PreviewFileIn(BaseModel):
    path: str = Field(..., max_length=240)
    content: str = Field(default="", max_length=200_000)
    encoding: str = Field(default="utf-8", pattern="^(utf-8|base64)$")


class PreviewBuildIn(BaseModel):
    files: list[PreviewFileIn] = Field(..., min_length=1, max_length=40)
    title: str = Field(default="Live Preview", max_length=120)
    tailwind: bool = True

    @field_validator("files")
    @classmethod
    def _no_duplicate_paths(cls, files: list[PreviewFileIn]) -> list[PreviewFileIn]:
        seen: set[str] = set()
        for f in files:
            key = f.path.strip().lower()
            if key in seen:
                raise ValueError(f"Duplicate file path: {f.path}")
            seen.add(key)
        return files


class ArtifactPreviewIn(BaseModel):
    artifact_id: str = Field(..., min_length=1, max_length=80)
    title: str = Field(default="Artifact Preview", max_length=120)


class PreviewMetaOut(BaseModel):
    preview_id: str
    title: str
    files: list[str]
    external_deps: list[str]
    warnings: list[str]
    bytes: int
    created_at: float
    expires_at: float
    hits: int
    url: str
    studio_url: str
    download_url: str


# ── helpers ─────────────────────────────────────────────────────────────


def _owner(user: dict | None) -> str | None:
    if not user:
        return None
    return user.get("sub") or user.get("user_id")


def _content_to_bytes(content: str, encoding: str) -> bytes | str:
    if encoding == "base64":
        import base64

        try:
            return base64.b64decode(content, validate=True)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail="Invalid base64 file content.") from exc
    return content


def _meta(entry, request: Request) -> PreviewMetaOut:
    base = str(request.base_url).rstrip("/")
    pid = entry.preview_id
    return PreviewMetaOut(
        **entry.meta(),
        url=f"{base}/api/v1/preview/p/{pid}",
        studio_url=f"{base}/api/v1/preview/p/{pid}/studio",
        download_url=f"{base}/api/v1/preview/p/{pid}/download.zip",
    )


def _sandbox_csp() -> str:
    """CSP for a *user-code* document: opaque sandbox + pinned allowlist.

    বাংলা: ``allow-scripts`` দিলেও ``allow-same-origin`` নেই — ফলে প্রিভিউ
    ডকুমেন্টের origin opaque; আমাদের cookies/localStorage-এ পৌঁছানো অসম্ভব।
    """
    # বাংলা: ইউজার-কোড পেজ — কেবল নিজের studio (same-origin) ফ্রেম করতে পারে।
    # third-party origin যোগ করা মানে অন্য সাইটে ক্লিকজ্যাকিং-সারফেস খোলা; তাই নয়।
    frames = ["'self'"]
    frame_ancestors = " ".join(dict.fromkeys(frames))  # dedupe, order-preserving
    return (
        "sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads allow-pointer-lock; "
        "default-src 'none'; "
        "script-src 'unsafe-inline' https://unpkg.com https://esm.sh; "
        "style-src 'unsafe-inline'; "
        "img-src data: blob: https:; "
        "font-src data: https:; "
        "connect-src https: ; "
        "media-src https: data: blob:; "
        "frame-src https:; "
        f"frame-ancestors {frame_ancestors}; "
        "base-uri 'none'; form-action 'none'"
    )


def _preview_headers() -> dict[str, str]:
    # বাংলা: যদি সামনের কোনো middleware আবার jugaad করে X-Frame-Options চাপিয়ে দেয় —
    # SAMEORIGIN-ই রাখি (studio একই origin-এ), DENY কখনো নয়।
    return {
        "Content-Security-Policy": _sandbox_csp(),
        "X-Frame-Options": "SAMEORIGIN",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store, max-age=0",
        "X-Robots-Tag": "noindex, nofollow",
        "Cross-Origin-Opener-Policy": "same-origin",
    }


def _build_and_store(payload: PreviewBuildIn, user: dict, request: Request) -> PreviewMetaOut:
    files = [
        PreviewFile(path=f.path, content=_content_to_bytes(f.content, f.encoding), encoding=f.encoding)
        for f in payload.files
    ]
    try:
        built = build_preview(files, title=payload.title, tailwind=payload.tailwind)
    except PreviewBuildError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    entry = live_preview_store.put(
        title=payload.title,
        html=built.html,
        files=built.files,
        external_deps=built.external_deps,
        warnings=built.warnings,
        owner=_owner(user),
        sources={
            f.path: f.content for f in payload.files if isinstance(f.content, str)
        },
    )
    logger.info(
        "Live preview created: %s (%d files, %d bytes, owner=%s)",
        entry.preview_id,
        len(entry.files),
        entry.size,
        _owner(user),
    )
    return _meta(entry, request)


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
        return HTMLResponse(
            render_error_page(f"This demo could not be built: {exc}"),
            status_code=500,
            headers={"Cache-Control": "no-store"},
        )
    return HTMLResponse(content=built.html, headers=_preview_headers())


# ── routes (public-by-capability) ───────────────────────────────────────


class PreviewRebuildIn(BaseModel):
    files: list[PreviewFileIn] = Field(..., min_length=1, max_length=40)
    title: str | None = Field(default=None, max_length=120)


# বাংলা: capability-token-ই অনুমতি — কিন্তু CPU-বাজেট রক্ষায় প্রতি প্রিভিউ-এ
# রিবিল্ড রেট-লিমিট (sliding window, in-process)।
_REBUILD_WINDOW_SECONDS = 60
_REBUILD_MAX_PER_WINDOW = 30
_rebuild_hits: dict[str, list[float]] = {}
_rebuild_lock = __import__("threading").Lock()


def _rebuild_allowed(preview_id: str) -> bool:
    import time

    now = time.time()
    with _rebuild_lock:
        hits = [t for t in _rebuild_hits.get(preview_id, []) if now - t < _REBUILD_WINDOW_SECONDS]
        if len(hits) >= _REBUILD_MAX_PER_WINDOW:
            _rebuild_hits[preview_id] = hits
            return False
        hits.append(now)
        _rebuild_hits[preview_id] = hits
    return True


@router.post("/p/{preview_id}/rebuild", response_model=PreviewMetaOut, include_in_schema=False)
async def rebuild_preview(preview_id: str, payload: PreviewRebuildIn, request: Request) -> PreviewMetaOut:
    """Capability-token-এর অধীনে নতুন ফাইল-সেট দিয়ে একই প্রিভিউ রিবিল্ড।

    বাংলা: studio-র "Run" বাটন এটাই ব্যবহার করে — ফলে প্রিভিউ পেজটি Bearer-টোকেন
    ছাড়াই (কেবল capability URL-এ) কাজ করে; অথচ নতুন কিছুই প্রকাশ পায় না,
    কারণ টোকেন-ধারীর ইতিমধ্যেই পেজটি পড়ার ক্ষমতা আছে। পুরোনো owner অপরিবর্তিত।
    """
    entry = live_preview_store.get(preview_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Preview not found or expired.")
    if not _rebuild_allowed(preview_id):
        raise HTTPException(status_code=429, detail="Too many rebuilds for this preview. Try again in a minute.")
    files = [
        PreviewFile(path=f.path, content=_content_to_bytes(f.content, f.encoding), encoding=f.encoding)
        for f in payload.files
    ]
    try:
        built = build_preview(files, title=payload.title or entry.title)
    except PreviewBuildError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # ইন-প্লেস আপডেট: একই token, নতুন বিল্ড (owner/TTL অপরিবর্তিত)
    entry.html = built.html
    entry.files = built.files
    entry.external_deps = built.external_deps
    entry.warnings = built.warnings
    entry.sources = {
        f.path: f.content for f in payload.files if isinstance(f.content, str)
    }
    logger.info("Live preview rebuilt: %s (%d files)", preview_id, len(entry.files))
    return _meta(entry, request)


@router.get("/p/{preview_id}", response_class=HTMLResponse, include_in_schema=False)
async def render_preview(preview_id: str) -> Response:
    entry = live_preview_store.get(preview_id, count_hit=True)
    if entry is None:
        return HTMLResponse(
            render_error_page(
                "This preview has expired or does not exist. Ask the assistant to "
                "re-run it, or create a new one from the same files.",
            ),
            status_code=404,
            headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
        )
    # বাংলা: YAML-openapi-তে HTML-response টাইপ হয়ে গেলেও body আসলে বান্ডল-পেজ
    return HTMLResponse(content=entry.html, headers=_preview_headers())


@router.get("/p/{preview_id}/studio", response_class=HTMLResponse, include_in_schema=False)
async def render_studio(preview_id: str) -> Response:
    entry = live_preview_store.get(preview_id)
    if entry is None:
        return HTMLResponse(
            render_error_page("This preview session has expired. Re-run the build to get a new studio."),
            status_code=404,
            headers={"Cache-Control": "no-store"},
        )
    from core.services.preview_studio import render_studio_page, studio_headers

    # studio-পেজ নিজের কঠোর CSP চালায় (ইউজার-কোড-iframe-কে 'self' ফ্রেমিং দিতে হয়)
    return HTMLResponse(content=render_studio_page(entry), headers=studio_headers())


@router.get("/p/{preview_id}/download.zip", include_in_schema=False)
async def download_preview_zip(preview_id: str) -> Response:
    """Bundle-টা ফিরিয়ে দেই zip হিসেবে; সাথে ``preview.html`` নিজেই রাখি।

    বাংলা: প্রিভিউ bundle কেবল final artifact; declared source-ফাইলগুলো এর ভেতরে
    inline করা থাকে — তাই ``preview.html``-ই deploy-যোগ্য একক ফাইল।
    """
    entry = live_preview_store.get(preview_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Preview not found or expired.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("preview.html", entry.html)
        zf.writestr(
            "README.txt",
            "SupremeAI Live Preview\n"
            f"title: {entry.title}\n"
            f"files: {', '.join(entry.files)}\n"
            "preview.html হলো self-contained, deploy-যোগ্য বিল্ড (React উMD + বান্ডল inline)।\n",
        )
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{_safe_filename(entry.title)}.zip"',
            "Cache-Control": "no-store",
        },
    )


def _safe_filename(title: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_ " else "-" for ch in title).strip()
    return (cleaned or "preview")[:60].replace(" ", "-")


__all__ = ["router"]
