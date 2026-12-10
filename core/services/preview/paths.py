"""ফাইল-পাথ ভ্যালিডেশন ও এক্সটেনশন-প্রেডিকেট।"""

from __future__ import annotations

import re

from core.services.preview.limits import (
    MAX_NAME_LEN,
    PreviewBuildError,
    _CSS_EXTS,
    _IMAGE_EXTS,
    _JS_EXTS,
)


_SAFE_PATH = re.compile(r"^[A-Za-z0-9._@\-/]+$")


def _normalize_path(raw: str) -> str:
    """Reject traversal / absolute / weird names — return a clean relative path.

    বাংলা: প্রিভিউ ফাইল-সিস্টেমে লেখা হয় না, তবু পাথটা স্যানিটাইজ করা জরুরি —
    dev-server-এর মতো ``/src/App.tsx`` বা ``../`` এলে ব্রাউজার-সাইড
    রেজলিউশন এলোমেলো হয়ে যেত।
    """
    if not isinstance(raw, str) or not raw.strip():
        raise PreviewBuildError("Every file needs a non-empty path.")
    path = raw.replace("\\", "/").strip()
    if len(path) > MAX_NAME_LEN:
        raise PreviewBuildError(f"Path too long: {path[:40]}…")
    while path.startswith("./"):
        path = path[2:]
    path = path.lstrip("/")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise PreviewBuildError(f"Unsafe file path rejected: {raw!r}")
    clean = "/".join(parts)
    if not _SAFE_PATH.match(clean):
        raise PreviewBuildError(f"Unsupported characters in path: {raw!r}")
    return clean


def _is_javascript(path: str) -> bool:
    return path.endswith(_JS_EXTS) or path.endswith((".mjs", ".js")) and not path.endswith(".json")


def _is_css(path: str) -> bool:
    return path.endswith(_CSS_EXTS)


def _is_image(path: str) -> bool:
    return path.endswith(_IMAGE_EXTS)


def _is_entry_html(path: str) -> bool:
    return path in ("index.html", "src/index.html", "public/index.html") or path.endswith("/index.html")
