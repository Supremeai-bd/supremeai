"""ESM/UMD হেড: import-map বনাম UMD ``<script>`` ট্যাগ (SRI-পিন)।

বাংলা: ``react`` ছাড়া অন্য প্যাকেজ থাকলে import-map লাগে (ESM), নইলে হালকা
UMD ট্যাগই যথেষ্ট। সিদ্ধান্ত এখানে এক জায়গায়, টেস্টও তাই সহজ।
"""

from __future__ import annotations

import json

from core.services.preview.limits import CDN_SCRIPTS, _JSX_EXTS, PreviewFile
from core.services.preview.resolve import _as_text, _import_map

__all__ = ["_esm_head", "_has_jsx", "_needs_esm", "_umd_scripts"]


def _needs_esm(deps: set[str]) -> bool:
    return bool(deps - {"react", "react-dom", "react-dom/client"})


def _esm_head(deps: set[str]) -> str:
    imap = _import_map(deps | {"react", "react-dom", "react-dom/client"})
    return f'<script type="importmap">{json.dumps({"imports": imap}, ensure_ascii=False)}</script>'


def _umd_scripts(deps: set[str]) -> str:
    """React-এর UMD ট্যাগ (SRI-পিন করা); react/react-dom ক্রম রক্ষা করে।"""
    order = ["react", "react-dom"]
    names = [n for n in order if n in deps] + sorted(d for d in deps if d not in order)
    tags = []
    for name in names:
        lib = CDN_SCRIPTS.get(name)
        if not lib:
            continue
        tags.append(
            f'<script src="{lib["url"]}" integrity="{lib["integrity"]}" '
            'crossorigin="anonymous"></script>'
        )
    return "\n".join(tags)


def _has_jsx(files: dict[str, PreviewFile]) -> bool:
    """কোডে JSX আছে কি না (Babel-ফলব্যাক লাগবে কি না বোঝার heuristic)।"""
    return any(
        f.path.endswith(_JSX_EXTS) and "<" in _as_text(f) for f in files.values()
    )
