"""প্রিভিউ তৈরি + স্টোরে রাখা (payload → bundle → meta)।

বাংলা: রাউট-হ্যান্ডলার থেকে ভারী অংশ সরানো — aquí কেবল "বিল্ড করে স্টোর"।
স্টোর-লিমিট/বাজেট :mod:`core.services.live_preview_store`-এ, বান্ডলিং
:mod:`core.services.live_preview`-এ।
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

from core.api.routes.preview_schemas import PreviewBuildIn, PreviewMetaOut
from core.monitoring.logging_config import logger
from core.services.live_preview import (
    PreviewBuildError,
    PreviewFile,
    build_preview,
    render_error_page,
)
from core.services.live_preview_store import live_preview_store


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


