"""চূড়ান্ত HTML অ্যাসেম্বলি — JS-এন্ট্রি বা HTML-এন্ট্রি দুই পথেই।

বাংলা: ``_assemble_from_js`` (প্রি-লিংকড IIFE) আর ``_assemble_from_html``
(সরাসরি HTML) আলাদা মডিউলে — linking-এর লজিক হালকা রাখতে।
"""

from __future__ import annotations

import html
import json
import re

from core.services.preview.document import (
    _COMPILE_BOOT,
    _ERROR_BRIDGE,
    _STANDALONE_APP_BODY,
    _document,
    _script_safe,
)
from core.services.preview.esm import _esm_head, _has_jsx, _needs_esm, _umd_scripts
from core.services.preview.limits import PreviewFile, _CSS_EXTS, _JS_EXTS, _JSX_EXTS
from core.services.preview.paths import _is_css
from core.services.preview.resolve import _as_text
from core.services.preview.runtime import _module_link_code

__all__ = ["_assemble_from_html", "_assemble_from_js"]


def _assemble_from_js(
    files: dict[str, PreviewFile],
    entry_js: str,
    css_text: str,
    tailwind_css: str,
    deps: set[str],
    title: str,
) -> str:
    js, imported_css, warnings = _module_link_code(entry_js, files)
    if _has_jsx(files):
        deps = deps | {"react", "react-dom"}
    head_extra = _umd_scripts(deps)
    if _needs_esm(deps):
        head_extra += "\n" + _esm_head(deps)
    style = "\n".join([tailwind_css, css_text, imported_css])
    return _document(
        title=title,
        head_extra=head_extra,
        style=style,
        body=_STANDALONE_APP_BODY,
        script=js,
        warnings=warnings,
    )


def _assemble_from_html(
    files: dict[str, PreviewFile],
    entry_html: str,
    entry_js: str | None,
    css_text: str,
    tailwind_css: str,
    deps: set[str],
    title: str,
) -> str:
    source = _as_text(files[entry_html])
    js, imported_css, warnings = ("", "", [])
    if entry_js:
        js, imported_css, warnings = _module_link_code(entry_js, files)

    body_html = source
    m = re.search(r"<body[^>]*>([\s\S]*)</body>", body_html, re.IGNORECASE)
    if m:
        body_html = m.group(1)
    else:
        body_html = re.sub(r"<head[\s\S]*?</head>", "", body_html, flags=re.IGNORECASE)
    body_html = re.sub(r"<script\b[\s\S]*?</script[^>]*>", "", body_html, flags=re.IGNORECASE)
    body_html = re.sub(r"<link[^>]+rel=[\"']stylesheet[\"'][^>]*>", "", body_html, flags=re.IGNORECASE)
    body_html = re.sub(r"</body>|</html>", "", body_html, flags=re.IGNORECASE)

    title_m = re.search(r"<title[^>]*>([\s\S]*?)</title>", source, re.IGNORECASE)
    page_title = html.unescape(title_m.group(1).strip()) if title_m else title

    if js and _has_jsx(files):
        deps = deps | {"react", "react-dom"}
    head_extra = _umd_scripts(deps) if js else ""
    if js and _needs_esm(deps):
        head_extra += "\n" + _esm_head(deps)
    style = "\n".join([tailwind_css, css_text, imported_css])
    return _document(
        title=page_title,
        head_extra=head_extra,
        style=style,
        body=body_html.strip(),
        script=js,
        warnings=warnings,
    )
