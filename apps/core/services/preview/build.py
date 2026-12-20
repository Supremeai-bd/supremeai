"""``build_preview`` — প্রজেক্ট → একক রান-যোগ্য HTML (পাবলিক বিল্ড এন্ট্রি)।"""

from __future__ import annotations

import re
from typing import Any

from core.services.preview.document import _document  # noqa: F401 — re-export
from core.services.preview import limits as _limits
from core.services.preview.limits import (
    BuiltPage,
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    PreviewBuildError,
    PreviewFile,
    _CSS_EXTS,
    _IGNORED_EXTS,
    _REJECTED_EXTS,
)
from core.services.preview.assemble import (  # noqa: F401 — re-export for tests
    _assemble_from_html,
    _assemble_from_js,
)
from core.services.preview.runtime import _module_link_code  # noqa: F401
from core.services.preview.paths import (
    _is_css,
    _is_entry_html,
    _is_image,
    _is_javascript,
    _normalize_path,
)
from core.services.preview.resolve import (
    _as_text,
    _detect_external_deps,
    _import_map,
    _resolve_module,
    _strip_query,
)
from core.services.preview.typescript import _strip_ts_types  # noqa: F401

def build_preview(
    files: list[PreviewFile] | list[dict[str, Any]],
    *,
    title: str = "Live Preview",
    tailwind: bool = True,
) -> BuiltPage:
    """একটি বহু-ফাইল প্রজেক্ট → একক self-contained HTML (runs in iframe)."""
    normalized = _prepare_files(files)
    warnings: list[str] = []

    entry_html = _find_entry_html(normalized)
    entry_js = _find_entry_js(normalized, entry_html)
    if entry_js is None and entry_html is None:
        raise PreviewBuildError(
            "No entry file found — the project needs at least one of "
            "index.html, src/main.tsx, src/main.jsx or src/index.ts."
        )

    deps = _detect_external_deps(normalized)
    if deps - {"react", "react-dom", "react-dom/client"}:
        # ইমপোর্ট-ম্যাপ দিয়ে ESM লোড হবে — মানে multiple HTTP request
        warnings.append(
            "Third-party packages load from esm.sh CDN; use code that degrades "
            "gracefully if the sandbox has no network."
        )

    css_text = "\n\n".join(
        f"/* ── {p} ── */\n{_as_text(f)}" for p, f in normalized.items() if _is_css(p)
    )
    tailwind_css = ""
    if tailwind:
        from core.services.tailwind_lite import extract_used_utilities, utilities_to_css

        scan = " ".join(_as_text(f) for f in normalized.values())
        utilities = extract_used_utilities(scan)
        tailwind_css = utilities_to_css(utilities)
        if not utilities:
            warnings.append("No Tailwind utility classes detected in the source.")

    if entry_html is not None:
        html_doc = _assemble_from_html(normalized, entry_html, entry_js, css_text, tailwind_css, deps, title)
    else:
        html_doc = _assemble_from_js(normalized, entry_js, css_text, tailwind_css, deps, title)

    size = len(html_doc.encode("utf-8"))
    cap = _limits.MAX_BUNDLE_BYTES  # runtime lookup — operator/test override চলে
    if size > cap:
        raise PreviewBuildError(f"Bundle is {size // 1024} KB, over the {cap // 1024} KB preview limit.")
    return BuiltPage(
        html=html_doc,
        files=sorted(normalized),
        external_deps=sorted(deps),
        warnings=warnings,
    )


def _prepare_files(files: list[PreviewFile] | list[dict[str, Any]]) -> dict[str, PreviewFile]:
    if not files:
        raise PreviewBuildError("No files supplied.")
    if len(files) > _limits.MAX_FILES:
        raise PreviewBuildError(f"Too many files (max {_limits.MAX_FILES}).")
    out: dict[str, PreviewFile] = {}
    total = 0
    for raw in files:
        f = raw if isinstance(raw, PreviewFile) else PreviewFile(
            path=str(raw.get("path", "")),
            content=raw.get("content", ""),
            encoding=str(raw.get("encoding", "utf-8")),
        )
        path = _normalize_path(f.path)
        content = f.content
        if isinstance(content, str):
            data = content.encode("utf-8")
        else:
            data = bytes(content)
        if len(data) > _limits.MAX_FILE_BYTES:
            raise PreviewBuildError(f"File too large: {path} ({len(data) // 1024} KB).")
        total += len(data)
        if total > _limits.MAX_TOTAL_BYTES:
            raise PreviewBuildError(f"Project too large (limit {_limits.MAX_TOTAL_BYTES // 1024} KB).")
        if path.endswith(_REJECTED_EXTS):
            raise PreviewBuildError(
                f"Executable/script files are not allowed in a preview: {path}"
            )
        if path.endswith(_IGNORED_EXTS):
            continue
        if path.endswith((".html", ".htm")) and not _is_entry_html(path):
            raise PreviewBuildError(f"Only index.html may be an HTML entry, not {path}.")
        out[path] = PreviewFile(path=path, content=data, encoding=f.encoding)
    return out


def _find_entry_html(files: dict[str, PreviewFile]) -> str | None:
    for cand in ("index.html", "src/index.html", "public/index.html"):
        if cand in files:
            return cand
    for p in files:
        if p.endswith("/index.html"):
            return p
    return None


def _find_entry_js(files: dict[str, PreviewFile], entry_html: str | None) -> str | None:
    # index.html-এ থাকা <script type="module" src="..."> আগে দেখি
    if entry_html:
        text = _as_text(files[entry_html])
        m = re.search(r'<script[^>]+type=["\']module["\'][^>]*src=["\']([^"\']+)["\']', text)
        if m:
            resolved = _resolve_module(_strip_query(m.group(1).lstrip("/")), files)
            if resolved:
                return resolved
    for cand in ("src/main.tsx", "src/main.jsx", "src/index.tsx", "src/index.jsx", "src/main.ts", "src/main.js", "src/index.ts", "src/App.tsx", "main.tsx", "main.jsx", "index.tsx", "index.jsx"):
        if cand in files:
            return cand
    js_files = [p for p in files if _is_javascript(p) and not p.endswith(".d.ts")]
    if len(js_files) == 1:
        return js_files[0]
    return None
