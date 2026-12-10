"""মডিউল-লিংকার: ES import/export পুনর্লিখন ও CommonJS-র্যাপিং।

বাংলা: ব্রাউজারে ``import`` চলে না (আমরা single-file)। তাই বিল্ডের সময়েই
প্রতিটি ফাইল ``__def``-এ মোড়া হয়, ``import`` → ``require``, ``export`` →
``exports``। রানটাইম (লোডার JS) আলাদা মডিউলে — :mod:`.runtime`; HTML জোড়া
লাগে :mod:`.assemble`-এ। এখানে কেবল ট্রান্সফর্ম।
"""

from __future__ import annotations

import html
import json
import re

from core.services.jsx_precompiler import JSXTransformError, precompile_jsx
from core.services.preview.limits import _JS_EXTS
from core.services.preview.paths import _is_css
from core.services.preview.resolve import (
    _as_text,
    _extract_imports,
    _join_relative,
    _resolve_module,
    _strip_query,
)
from core.services.preview.runtime import (  # noqa: F401 — back-compat re-export
    _IMPORT_COUNTER,
    _RUNTIME_PRELUDE,
    _module_link_code,
)
from core.services.preview.typescript import _strip_ts_types


__all__ = [
    "_RESIDUAL_JSX",
    "_bind_import",
    "_link_module",
    "_module_spec",
    "_residual_jsx",
    "_rewrite_exports",
    "_transform_module",
]


def _transform_module(source: str, path: str) -> str:
    """TS অ্যানোটেশন বাদ → JSX ``React.createElement``-এ রূপান্তর।

    বাংলা: ``precompile_jsx`` fail-soft — যেকোনো অচেনা কনস্ট্রাকশনে সোর্স
    অপরিবর্তিত ফেরত দেয়, আর ব্রাউজারে Babel ব্যাকআপ থাকে (নিচে ``_document``)।
    """
    is_js = path.endswith(_JS_EXTS)
    code = _strip_ts_types(source) if is_js else source
    if "<" not in code:
        return code
    from core.services.jsx_precompiler import JSXTransformError, precompile_jsx

    try:
        return precompile_jsx(code)
    except JSXTransformError:
        return code


#: প্রিকম্পাইল হয়নি এমন ফাইল (build চলাকালীন সংগৃহীত) — see ``_module_link_code``
_RESIDUAL_JSX: list[str] = []


def _residual_jsx(linked: str, raw: str) -> bool:
    """লিংক করা কোডে এখনো JSX-এর ট্যাগ-প্যাটার্ন আছে কি না (heuristic)।"""
    if "<" not in linked:
        return False
    return "<" in raw and bool(_JSX_TAG_RE.search(linked))


_JSX_TAG_RE = re.compile(r"<\s*(?:[A-Za-z][\w.:-]*|>)[\s/>]")


def _link_module(code: str) -> str:
    """একটি ES-মডিউল → module/exports/require-ভিত্তিক কোড (scoped)।"""
    out = code

    def import_repl(m: re.Match[str]) -> str:
        return _bind_import(m.group(1).strip(), _module_spec(m.group(2)))

    out = re.sub(
        r"\bimport\s+([\s\S]*?)\s+from\s*['\"]([^'\"]+)['\"]\s*;?",
        import_repl,
        out,
    )
    out = re.sub(
        r"\bimport\s*['\"]([^'\"]+)['\"]\s*;?",
        lambda m: f"require({json.dumps(_module_spec(m.group(1)))});",
        out,
    )
    out = re.sub(r"\bimport\s*\(([^)]*)\)", r"Promise.resolve(require(\1))", out)
    return _rewrite_exports(out)


def _module_spec(spec: str) -> str:
    """``/src/App`` → ``./src/App`` — যাতে __req একে external না ভাবে।"""
    return "." + spec if spec.startswith("/") else spec


def _bind_import(clause: str, spec: str) -> str:
    """``import A, { useX as X } from 'react'`` → destructure from require()।"""
    _IMPORT_COUNTER[0] += 1
    var = f"__imp{_IMPORT_COUNTER[0]}"
    lines = [f"var {var} = require({json.dumps(spec)});"]
    clause = clause.strip()
    if not clause:
        return " ".join(lines)

    named = re.search(r"\{([^}]*)\}", clause)
    star = re.search(r"\*\s*as\s+([A-Za-z_$][\w$]*)", clause)
    default_name = clause.split(",")[0].strip() if not clause.startswith(("{", "*")) else ""

    if star:
        lines.append(f"var {star.group(1)} = {var};")
    elif default_name:
        lines.append(
            f"var {default_name} = ({var} && {var}.default !== undefined) ? {var}.default : {var};"
        )
    if named:
        body = []
        for piece in named.group(1).split(","):
            piece = piece.strip()
            if not piece:
                continue
            if " as " in piece:
                orig, alias = [x.strip() for x in piece.split(" as ", 1)]
                body.append(f"{orig}: {alias}")
            else:
                body.append(piece)
        if body:
            lines.append(f"var {{ {', '.join(body)} }} = {var};")
    return " ".join(lines)



def _rewrite_exports(code: str) -> str:
    """export-ডিক্লারেশন → exports অ্যাসাইনমেন্ট; নাম অপরিবর্তিত থাকে।"""
    out = code
    tail: list[str] = []

    # `export default function Name(` / `export default class Name`
    m = re.search(
        r"\bexport\s+default\s+(?:async\s+)?(function\*?|class)\s+([A-Za-z_$][\w$]*)",
        out,
    )
    if m:
        name = m.group(2)
        out = re.sub(
            r"\bexport\s+default\s+(?=(?:async\s+)?(?:function\*?|class)\s+"
            + re.escape(name)
            + r")\b",
            "",
            out,
        )
        tail.append(f"exports.default = {name};")

    # `export default <expr>`
    out = re.sub(r"\bexport\s+default\s+", "exports.default = ", out)

    # `export { a, b as c } [from '...']`
    from_specs: list[str] = []

    def export_list(match: re.Match[str]) -> str:
        body = match.group(1)
        assigns = []
        for piece in body.split(","):
            piece = piece.strip()
            if not piece:
                continue
            if " as " in piece:
                local, exported = [x.strip() for x in piece.split(" as ", 1)]
            else:
                local = exported = piece
            assigns.append(f"exports[{json.dumps(exported)}] = {local};")
        return " ".join(assigns)

    out = re.sub(
        r"\bexport\s*\{([^}]*)\}\s*(?:from\s*['\"]([^'\"]+)['\"]\s*)?;?",
        export_list,
        out,
    )
    out = re.sub(r"\bexport\s*\*\s*from\s*['\"]([^'\"]+)['\"]\s*;?", "", out)

    # `export const x` / `export function f` / `export class C` / `export async function`
    def named_decl(match: re.Match[str]) -> str:
        indent, kind, name = match.group(1), match.group(2), match.group(3)
        tail.append(f"exports[{json.dumps(name)}] = {name};")
        return f"{indent}{kind}{name}"

    out = re.sub(
        r"(^|\n)([ \t]*)export\s+((?:async\s+)?(?:const|let|var)\s+|(?:async\s+)?function\*?\s+|class\s+)([A-Za-z_$][\w$]*)",
        lambda m: (tail.append(f"exports[{json.dumps(m.group(4))}] = {m.group(4)};")
                   or f"{m.group(1)}{m.group(2)}{m.group(3)}{m.group(4)}"),
        out,
    )
    if tail:
        # hoisting-নিরপেক্ষ: ফাংশন/ক্লাস ডিক্লারেশন আগে, তারপর exports
        out = out.rstrip() + "\n;" + " ".join(tail)
    return out


