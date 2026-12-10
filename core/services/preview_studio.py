"""Preview Studio — the mini-IDE page served next to every live preview.

বাংলা মন্তব্য
==============
প্রিভিউ শুধু "দেখা" নয় — টেক্সট-বক্সে কোড বদলালে সাথে সাথে (debounce 600ms)
``POST /api/v1/preview`` দিয়ে নতুন বিল্ড হয় এবং iframe reload হয়। ফলে ইউজার
AI-এর কোড *চালিয়ে* দেখতে পারে, বদলে দেখতে পারে — ঠিক যেমন Claude artifacts /
v0-এ হয়।

এই পেজটি:
* একই capability token-এ চলে (``/api/v1/preview/p/{id}/studio``) — আলাদা auth নেই;
* iframe-টি ``sandbox="allow-scripts allow-forms allow-popups allow-modals"``
  (``allow-same-origin`` নেই) — ইউজার-কোড মূল অ্যাপের origin-এ পৌঁছাতে পারে না;
* ফাইল-ট্যাব, লাইন-সংখ্যা, Ctrl/Cmd+S, reset, zip-download, new-tab সব আছে।

Zero-build: কোনো ফ্রেমওয়ার্ক/স্টাইলশিট-File নেই — একটি self-contained HTML।
"""

from __future__ import annotations

import html
import json
from typing import Any

from core.services.studio_template import STUDIO_TEMPLATE as _STUDIO_TEMPLATE

_CSP = (
    "sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads; "
    "default-src 'none'; "
    "style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; "
    "img-src data: https:; "
    "font-src data:; "
    "connect-src 'self'; "
    "frame-src 'self'; "
    "form-action 'none'; "
    "base-uri 'none'"
)


def studio_headers() -> dict[str, str]:
    return {
        "Content-Security-Policy": _CSP,
        "X-Frame-Options": "SAMEORIGIN",
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Robots-Tag": "noindex, nofollow",
    }


_EXT_LANG = {
    ".tsx": "tsx",
    ".ts": "ts",
    ".jsx": "jsx",
    ".js": "js",
    ".mjs": "js",
    ".css": "css",
    ".html": "html",
}


def _lang(path: str) -> str:
    for ext, name in _EXT_LANG.items():
        if path.endswith(ext):
            return name
    return "text"


def _readonly(path: str) -> bool:
    return not any(path.endswith(ext) for ext in _EXT_LANG)


def render_studio_page(entry: Any) -> str:
    """Build the mini-IDE HTML for one stored preview entry."""
    preview_id = html.escape(str(entry.preview_id))
    title = html.escape(str(entry.title or "Live Preview"))
    sources: dict[str, str] = dict(getattr(entry, "sources", {}) or {})
    files_list: list[str] = [p for p in getattr(entry, "files", []) if p in sources] or list(sources)
    warnings: list[str] = list(getattr(entry, "warnings", []) or [])
    deps: list[str] = list(getattr(entry, "external_deps", []) or [])

    initial = files_list[0] if files_list else ""
    payload = json.dumps(
        {
            "previewId": str(entry.preview_id),
            "title": str(entry.title or "Live Preview"),
            "files": files_list,
            "contents": {p: sources[p] for p in files_list},
            "readonly": {p: _readonly(p) for p in files_list},
            "langs": {p: _lang(p) for p in files_list},
            "warnings": warnings,
            "externalDeps": deps,
            "initial": initial,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    return _STUDIO_TEMPLATE.replace("__TITLE__", title).replace(
        "__PREVIEW_ID__", preview_id
    ).replace("__BOOTSTRAP__", payload)

__all__ = ["render_studio_page", "studio_headers"]
