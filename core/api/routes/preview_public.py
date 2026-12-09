"""Capability-token ভিত্তিক পাবলিক রাউট: rebuild, render, studio, zip।

বাংলা: এই রাউটগুলো auth হেডার ছাড়াই চলে — because iframe/নতুন ট্যাব হেডার
পাঠাতে পারে না। তাই একমাত্র "চাবি" হলো ১২৮-বিট র‍্যান্ডম ``preview_id``
(TTL-সীমিত, ``no-store``), আর rebuild-এ ছোট রেট-লিমিট।
"""

from __future__ import annotations

import asyncio
import io
import zipfile

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from core.api.routes.preview_build import _build_and_store, _content_to_bytes, _meta, _owner
from core.api.routes.preview_headers import _preview_headers, _sandbox_csp
from core.api.routes.preview_schemas import PreviewBuildIn, PreviewFileIn, PreviewMetaOut
from core.monitoring.logging_config import logger
from core.services.live_preview import (
    PreviewBuildError,
    PreviewFile,
    build_preview,
    render_error_page,
)
from core.services.live_preview_store import live_preview_store

router = APIRouter(tags=["Live Preview"])  # প্রিফিক্স :mod:`.live_preview`-এ যোগ হয়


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
