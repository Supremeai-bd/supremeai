"""Live Preview — একটি বহু-ফাইল প্রজেক্ট ব্রাউজারে *সত্যিই* চালানো।

বাংলা মন্তব্য
==============
আগে যেকোনো "অ্যাপ" বানালে শুধু কোড (zip / ফাইল-লিস্ট) মিলত — আসল প্রিভিউ
হতো না। এই মডিউল সেটাই ভরে: ``index.html`` + ``src/main.tsx`` + ``App.tsx``
+ CSS সব এক HTML-এ বান্ডল হয়, যেটা iframe-এ সঙ্গে সঙ্গে চলে।

ধাপগুলো (এখন ভাগ করা প্যাকেজ :mod:`core.services.preview`)
----------------------------------------------------------
* ``limits``      — সীমা, SRI-পিন করা CDN, ``PreviewFile``/``BuiltPage``
* ``paths``       — পাথ স্যানিটাইজ + এক্সটেনশন প্রেডিকেট
* ``typescript``  — TS/TSX → JS (transpile-only; টাইপ-চেক নয়)
* ``resolve``     — import → ফাইল, এক্সটার্নাল ডিপেন্ডেন্সি
* ``linking``     — CJS লিংকার (single IIFE), CSS stub, JSX precompile হুক
* ``document``    — sandbox-নিরাপদ HTML শেল + error bridge + কম্পাইল-বুট
* ``errors``      — নিরাপদ এরর পেজ

এই মডিউলটি শুধু *পাবলিক API* — পুরনো ইমপোর্ট-পাথ (``core.services.live_preview``)
অপরিবর্তিত রাখতে সব নাম এখান থেকে re-export হয়। কোনো কোড এখানে *রান* হয় না;
ইউজার-কোড ব্রাউজারেই চলে, আর sandbox/seam দায়িত্ব ``api/routes/live_preview.py``-এর।
"""

from __future__ import annotations

from core.services.preview.build import (  # noqa: F401 — public surface
    build_preview,
    _find_entry_html,
    _find_entry_js,
    _module_link_code,
    _prepare_files,
)
from core.services.preview.document import (  # noqa: F401 — public surface
    _COMPILE_BOOT,
    _ERROR_BRIDGE,
    _STANDALONE_APP_BODY,
    _document,
    _script_safe,
)
from core.services.preview.errors import render_error_page  # noqa: F401
from core.services.preview.limits import (  # noqa: F401 — public surface
    BABEL_CDN,
    CDN_SCRIPTS,
    MAX_BUNDLE_BYTES,
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_NAME_LEN,
    MAX_TOTAL_BYTES,
    PREVIEW_SELF_CONTAINED,
    BuiltPage,
    PreviewBuildError,
    PreviewFile,
    _CSS_EXTS,
    _FONT_EXTS,
    _IGNORED_EXTS,
    _IMAGE_EXTS,
    _JS_EXTS,
    _REJECTED_EXTS,
)
from core.services.preview.linking import (  # noqa: F401 — public surface
    _RESIDUAL_JSX,
    _link_module,
    _residual_jsx,
    _rewrite_exports,
    _transform_module,
)
from core.services.preview.esm import (  # noqa: F401 — public surface
    _esm_head,
    _has_jsx,
    _needs_esm,
    _umd_scripts,
)
from core.services.preview.assemble import (  # noqa: F401 — public surface
    _assemble_from_html,
    _assemble_from_js,
)
from core.services.preview.paths import (  # noqa: F401 — public surface
    _is_css,
    _is_entry_html,
    _is_image,
    _is_javascript,
    _normalize_path,
)
from core.services.preview.resolve import (  # noqa: F401 — public surface
    _as_text,
    _detect_external_deps,
    _extract_imports,
    _import_map,
    _resolve_module,
)
from core.services.preview.typescript import _strip_ts_types  # noqa: F401

__all__ = [
    "BuiltPage",
    "PreviewBuildError",
    "PreviewFile",
    "build_preview",
    "render_error_page",
]
