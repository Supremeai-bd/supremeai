"""মডিউল-রেজলিউশন: import → ফাইল, এক্সটার্নাল ডিপেন্ডেন্সি সনাক্তকরণ।"""

from __future__ import annotations

import re

from core.services.preview.limits import CDN_SCRIPTS, PreviewFile
from core.services.preview.paths import _is_javascript


def _resolve_module(spec: str, files: dict[str, PreviewFile]) -> str | None:
    """``./App``, ``../components/Card`` → files-এ থাকা আসল পাথ।"""
    base = spec.strip()
    candidates = [base]
    for ext in (".tsx", ".jsx", ".ts", ".js", ".mjs", ".css", ".json"):
        candidates.append(base + ext)
    for ext in (".tsx", ".jsx", ".ts", ".js", ".css"):
        candidates.append(base + "/index" + ext)
    for cand in candidates:
        if cand in files:
            return cand
    # case-insensitive fallback (Windows-এ লেখা প্রজেক্ট)
    lowered = {p.lower(): p for p in files}
    for cand in candidates:
        if cand.lower() in lowered:
            return lowered[cand.lower()]
    return None


def _extract_imports(code: str) -> list[str]:
    specs: list[str] = []
    for m in re.finditer(r"\b(?:import|export)\s+(?:[\s\S]*?)\bfrom\s*['\"]([^'\"]+)['\"]", code):
        specs.append(m.group(1))
    for m in re.finditer(r"\bimport\s*['\"]([^'\"]+)['\"]", code):
        specs.append(m.group(1))
    for m in re.finditer(r"\bimport\s*\(\s*['\"]([^'\"]+)['\"]\s*\)", code):
        specs.append(m.group(1))
    return specs


def _detect_external_deps(files: dict[str, PreviewFile]) -> set[str]:
    deps: set[str] = set()
    for f in files.values():
        if not _is_javascript(f.path):
            continue
        text = _as_text(f)
        for spec in _extract_imports(text):
            if spec.startswith((".", "/")):
                continue
            if spec in ("react", "react-dom", "react-dom/client"):
                deps.add("react")
            elif spec in ("framer-motion", "lucide-react", "clsx", "tailwind-merge", "react-router-dom", "@tanstack/react-query", "axios", "recharts"):
                deps.add(spec)
    return deps


def _as_text(f: PreviewFile) -> str:
    if isinstance(f.content, bytes):
        return f.content.decode("utf-8", errors="replace")
    return f.content


def _import_map(deps: set[str]) -> dict[str, str]:
    pins = {
        "framer-motion": "https://esm.sh/framer-motion@11.11.17?external=react,react-dom",
        "lucide-react": "https://esm.sh/lucide-react@0.454.0?external=react",
        "clsx": "https://esm.sh/clsx@2.1.1",
        "tailwind-merge": "https://esm.sh/tailwind-merge@2.5.4",
        "react-router-dom": "https://esm.sh/react-router-dom@6.28.0?external=react,react-dom",
        "@tanstack/react-query": "https://esm.sh/@tanstack/react-query@5.59.20?external=react,react-dom",
        "axios": "https://esm.sh/axios@1.7.7",
        "recharts": "https://esm.sh/recharts@2.13.3?external=react,react-dom",
        "react": "https://esm.sh/react@18.3.1",
        "react-dom": "https://esm.sh/react-dom@18.3.1?external=react",
        "react-dom/client": "https://esm.sh/react-dom@18.3.1/client?external=react",
    }
    return {name: pins[name] for name in sorted(deps) if name in pins}


def _strip_query(path: str) -> str:
    return path.split("?", 1)[0].split("#", 1)[0]


def _join_relative(from_path: str, spec: str) -> str:
    if not spec.startswith("."):
        return spec.lstrip("/")
    base_parts = from_path.split("/")[:-1]
    for part in spec.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if base_parts:
                base_parts.pop()
        else:
            base_parts.append(part)
    return "/".join(base_parts)
