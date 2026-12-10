"""প্রিভিউ সীমা, বিল্ড-এরর ও ডেটা-টাইপ (SRI-পিন করা CDN এন্ট্রিসহ)।"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

# ── সীমা (OOM/DoS থামাতে) ────────────────────────────────────────────────
MAX_FILES = 40
MAX_FILE_BYTES = 200_000
MAX_TOTAL_BYTES = 1_000_000
MAX_BUNDLE_BYTES = 3_000_000
MAX_NAME_LEN = 240

# SRI (sha384) — pinned library builds the preview is allowed to load.
# বাংলা: unpkg থেকে লোড হওয়া লাইব্রেরি যেন কেউ বদলে দিতে না পারে — integrity
# না মিললে ব্রাউজার স্ক্রিপ্টটাই চালাবে না।
CDN_SCRIPTS: dict[str, dict[str, str]] = {
    "react": {
        "url": "https://unpkg.com/react@18.3.1/umd/react.production.min.js",
        # sha384 of npm react@18.3.1/umd/react.production.min.js (verified from the
        # published tarball — SRI mismatch ⇒ the browser refuses the script)
        "integrity": "sha384-DGyLxAyjq0f9SPpVevD6IgztCFlnMF6oW/XQGmfe+IsZ8TqEiDrcHkMLKI6fiB/Z",
    },
    "react-dom": {
        "url": "https://unpkg.com/react-dom@18.3.1/umd/react-dom.production.min.js",
        "integrity": "sha384-gTGxhz21lVGYNMcdJOyq01Edg0jhn/c22nsx0kyqP0TxaV5WVdsSH1fSDUf5YJj1",
    },
}

# JSX-কে ব্রাউজারেই কম্পাইল করে দেয় (ESM-এর ভেতরে JSX বৈধ নয়)। এই একটি
# স্ক্রিপ্টেই React/JSX/TS-এর সব সিনট্যাক্স কভার হয় — তাই আমাদের নিজের
# transpiler কেবল "বেস্ট-এফোর্ট প্রিচেক" (parse-error আগেই ধরা)।
BABEL_CDN = {
    "url": "https://unpkg.com/@babel/standalone@7.26.4/babel.min.js",
    "integrity": "sha384-x/ilTFv/u/eu6YSmkFDZl5V5Mm/pkxxcVv2cVJOrr1J0rvILhMvRBCy6yA75wYBj",
}

# সার্ভার-সাইডে JSX/TSX আগেই রূপান্তরিত হয়ে গেলে ব্রাউজারের আর Babel লাগে
# না (``jsx_precompiled=True``)। তখনই বেস্ট-effort ব্যাকআপ হিসেবে CDN রাখা হয়;
# ব্লকড/অফলাইন নেটওয়ার্কেও প্রিভিউ চলবে — খালি সাদা স্ক্রিন নয়।
PREVIEW_SELF_CONTAINED = os.getenv("SUPREMEAI_PREVIEW_SELF_CONTAINED", "true").lower() not in (
    "0",
    "false",
    "no",
)

_JS_EXTS = (".tsx", ".jsx", ".ts", ".mts", ".cts")
_JSX_EXTS = (".tsx", ".jsx", ".js", ".mjs", ".cjs")
_CSS_EXTS = (".css",)
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif")

__all__ = ["_CSS_EXTS", "_IMAGE_EXTS", "_JSX_EXTS", "_JS_EXTS"]
_FONT_EXTS = (".woff", ".woff2", ".ttf", ".otf")

# প্রিভিউ-প্রজেক্টে সাধারণত থাকে কিন্তু ব্রাউজার-রানটাইমে লাগে না → নীরবে বাদ
# (Vite-প্রজেক্টের package.json/tsconfig.json জমা দিলে বিল্ড ভাঙবে না)
_IGNORED_EXTS = (
    ".json",
    ".md",
    ".mdx",
    ".lock",
    ".txt",
    ".map",
    ".zip",
    ".tar",
    ".gz",
    ".yml",
    ".yaml",
    ".toml",
    ".env",
)

# এক্সিকিউটেবল/স্ক্রিপ্ট → স্পষ্ট এরর (নীরবে বাদ দেওয়া মানে ইউজার ভাবে ফাইল আছে)
_REJECTED_EXTS = (
    ".sh",
    ".bash",
    ".zsh",
    ".bat",
    ".cmd",
    ".ps1",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".wasm",
    ".jar",
)


class PreviewBuildError(ValueError):
    """User-facing, safe-to-return build error (never leaks internals)."""


@dataclass
class PreviewFile:
    path: str
    content: str | bytes
    encoding: str = "utf-8"  # utf-8 | base64


@dataclass
class BuiltPage:
    html: str
    files: list[str] = field(default_factory=list)
    external_deps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "html": self.html,
            "bytes": len(self.html.encode("utf-8")),
            "files": self.files,
            "external_deps": self.external_deps,
            "warnings": self.warnings,
        }
