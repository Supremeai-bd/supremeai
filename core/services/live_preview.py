"""Live Preview — a multi-file project the browser can *really* run.

বাংলা মন্তব্য
==============
আজ পর্যন্ত SupremeAI যেকোনো "অ্যাপ" বানালে শুধু কোড (zip / ফাইল-লিস্ট) দিত —
আসল প্রিভিউ কখনো হতো না, ফলে ইউজারको হাতে npm/Vite সেটআপ করে চালাতে হতো।
এই মডিউল সেই ফাঁকটা ভরে: একটি বহু-ফাইল প্রজেক্ট (index.html, src/main.tsx,
App.tsx, index.css, ...) সব ইন-প্রসেসে, কোনো নতুন ডিপেন্ডেন্সি ছাড়াই,
রান-যোগ্য একক HTML-এ বান্ডল করে।

Design (zero new Python dependency — Lightweight/DRY creed)
----------------------------------------------------------
* **TypeScript / TSX / JSX**  → transpile-only, stdlib ভিত্তিক stripper
  (``_strip_types``)। টাইপ-এরর এখানে ধরা হয় না — Vite/esbuild-এর মতো এটাও
  শুধু টাইপ মুছে দেয়; সিনট্যাক্স ভুল হলে esbuild-এর মেসেজ-সদৃশ এরর ফেরে।
* **CSS / Tailwind utility**  → ``core/services/tailwind_lite.py`` (কোনো
  নেটওয়ার্ক/CDN কল নয় — অ্যাপ অফলাইনেও চলে)।
* **React / ReactDOM / import map / জটিল ডিপেন্ডেন্সি** → কেবল তখনই CDN থেকে,
  যখন কোডে সত্যিই দরকার (``_detect_external_deps``)। অ্যাপ-কোড নিজে থেকে
  নেটওয়ার্কে যায় না; CDN শুধু লাইব্রেরি লোড করে (SRI + ``crossorigin``)।

Security posture
----------------
* এই মডিউল **শুধু টেক্সট তৈরি করে** — এখানে কিছু *রান* হয় না। ইউজার-কোড
  সার্ভারে execute হয় না; ব্রাউজারে চলে।
* Generated HTML নিজেই sandbox boundary নয় — এনডপয়েন্ট seam
  (``core/api/routes/live_preview.py``) সেটা হ্যান্ডেল করে: শুধু opaque
  token দিয়ে সার্ভ হয়, আর রেসপন্সে ``sandbox`` CSP + ``no-store`` থাকে।
"""

from __future__ import annotations

import base64
import html
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

from core.monitoring.logging_config import logger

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


# ── পাথ/নাম কঠোর ভ্যালিডেশন ──────────────────────────────────────────────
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


# ── TypeScript / JSX stripper ────────────────────────────────────────────
_IDENT = r"[A-Za-z_$][\w$]*"

# টাইপ-অ্যানোটেশন কেবল তখনই ধরবে যখন expression-context-এ; arrow/ternary
# ভুলভাবে না কাটতে প্রি-চেক করা হয়।
_GENERIC_TYPE_DECL = re.compile(
    r"^\s*(?:export\s+)?(?:declare\s+)?"
    r"(?:type\s+" + _IDENT + r"\s*(?:<[^>\n]*>)?\s*=[^;]*;"
    r"|interface\s+" + _IDENT + r"(?:\s*<[^>\n]*>)?(?:\s+extends\s+[^{]+)?\s*\{[^{}]*\})",
    re.MULTILINE,
)

_TS_MODIFIERS = re.compile(r"\b(?:private|public|protected|readonly|abstract|declare|override)\s+(?=[A-Za-z_$])")


def _strip_ts_types(code: str) -> str:
    """Best-effort TS → JS (transpile-only). Real TSC type-checking নয়।

    কাজের ক্রম (Important — order matters):
      1. ``import type`` ও ``export type`` লাইন / ``type``/``interface`` ডিক্লারেশন বাদ
      2. ``as const`` / ``as Type`` কাস্ট বাদ
      3. ``satisfies Type`` বাদ
      4. ``!`` non-null assertion (``x!.y``) বাদ
      5. ফাংশন প্যারাম / ভ্যারিয়েবলের টাইপ-অ্যানোটেশন বাদ
      6. generic type argument (``useState<number>``) বাদ
      7. access modifiers, ``enum`` → object
    """
    out = code

    # 1) type-only constructs
    out = re.sub(
        r"^\s*(?:import|export)\s+type\b[^;\n]*;?\s*$",
        "",
        out,
        flags=re.MULTILINE,
    )
    # object-shaped alias আগে (ব্রেস-ম্যাচিং), তারপর এক-লাইনের union/primitive alias
    out = _strip_object_type_aliases(out)
    out = re.sub(
        r"^\s*(?:export\s+)?type\s+" + _IDENT + r"\s*(?:<[^>\n]*>)?\s*=[^;\n]*;?\s*$",
        "",
        out,
        flags=re.MULTILINE,
    )
    out = _strip_interfaces(out)
    # declare module / declare global / declare function
    out = re.sub(r"^\s*declare\s+[\s\S]*?;\s*$", "", out, flags=re.MULTILINE)

    # 2/3) casts
    out = re.sub(r"\s+as\s+const\b", "", out)
    # `as Type` এক্সপ্রেশন-কাস্ট: ভেতরে space/`,` থাকলে ও পিছনে `=>`/`{`/`)`/`;`/`,`/`]`
    # থাকলেই কাটি — নইলে `list.map((t) as T)`-জাতীয় ভুল-কাটার ঝুঁকি।
    out = re.sub(
        r"\s+as\s+" + _IDENT + r"(?:<[^>\n]*>)?(?:\[\])*(?:\s*\|\s*" + _IDENT + r"(?:\[\])*)*"
        r"(?=\s*(?:=>|[;,)\]}\n]|$))",
        "",
        out,
    )
    out = re.sub(r"\s+satisfies\s+[A-Za-z_$][\w$.]*(?:<[^>\n]*>)?", "", out)

    # 4) non-null assertion (`x!`, `foo()!`, `'str'!`) — কেবল তখনই কাটি যখন পরে
    #    স্পষ্ট টার্মিনেটর; `!==` / `!` negation কখনো নয়।
    out = re.sub(r"([\w$\)\]'\"])\!(?=\s*[.,;)\]}])", r"\1", out)
    out = re.sub(r"([\w$\)\]'\"])\!(?=\s*\n)", r"\1", out)
    out = re.sub(r"([\w$\)\]])\!(?=\.)", r"\1", out)

    # 5) ফাংশন প্যারাম + ভ্যারিয়েবল টাইপ-অ্যানোটেশন
    out = _strip_variable_type_annotations(out)
    out = _strip_param_types(out)
    # ফাংশন রিটার্ন টাইপ:  `function f(a): Type {`  /  `const f = (a): Type =>`
    # ১) object-shaped return type (`): { a: string } {`)
    out = re.sub(r"(\)\s*)\:\s*\{[^{}]*\}\s*(?=(?:=>|\{))", r"\1 ", out)
    # ২) সাধারণ/union/generic return type
    out = re.sub(
        r"(\)\s*)\:\s*(?:[A-Za-z_$][\w$.<>\[\]|&\s,]*?)(?=\s*(?:=>|\{))",
        r"\1 ",
        out,
    )
    # class property types (`foo: string;`) — শুধু ডিক্লারেশন-অনুভূতি
    out = re.sub(
        r"^(\s*)(?:public\s+|private\s+|protected\s+|readonly\s+)*(" + _IDENT + r")\s*\?\s*:\s*[^=;\n]+(?=;)",
        r"\1\2",
        out,
        flags=re.MULTILINE,
    )
    # optional param / property (`x?:`) → `x:`
    out = re.sub(r"(\b" + _IDENT + r")\?\s*:", r"\1:", out)
    out = re.sub(r"(\b" + _IDENT + r")\?(?=\s*[,)])", r"\1", out)

    # 6) generic type arguments on calls/classes (heuristic)
    out = re.sub(
        r"(\b[A-Za-z_$][\w$.]*)<(\s*[A-Za-z_$][\w$.\[\]|&, <>{}:]*?)>(?=\s*[([.])",
        r"\1",
        out,
    )
    out = re.sub(
        r"(useState|useRef|useMemo|useCallback|createContext|useReducer|forwardRef|memo)"
        r"<[^>\n]*>(?=\s*\()",
        r"\1",
        out,
    )

    # 7) enum → plain object
    out = _ts_enum_to_object(out)
    out = _TS_MODIFIERS.sub("", out)

    # খালি লাইন-স্তূপ পরিষ্কার
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out


_VAR_DECL_RE = re.compile(r"\b(let|const|var)\s+(" + _IDENT + r")\s*\??\s*:")


def _strip_variable_type_annotations(code: str) -> str:
    """``const x: Type = …`` → ``const x = …`` (depth-aware, brace/generic-safe)।

    বাংলা: টাইপ-অংশে ``;`` (object type), ``,`` (generic) আর ``=>`` (function
    type) থাকতে পারে — তাই সাধারণ regex নয়; ব্র্যাকেট-গভীরতা গুনে টাইপ-সেগমেন্ট
    চিহ্নিত করে বাদ দিই।
    """
    pieces: list[str] = []
    pos = 0
    for m in _VAR_DECL_RE.finditer(code):
        if m.start() < pos:
            continue
        i = m.end()
        depth = 0
        quote: str | None = None
        while i < len(code):
            ch = code[i]
            nxt = code[i + 1] if i + 1 < len(code) else ""
            if quote:
                if ch == "\\":
                    i += 2
                    continue
                if ch == quote:
                    quote = None
                i += 1
                continue
            if ch in ("'", '"', "`"):
                quote = ch
                i += 1
                continue
            if depth == 0 and ch == "=" and nxt == ">":
                i += 2  # function type arrow — টাইপেরই অংশ
                continue
            if ch in "([{<":
                depth += 1
            elif ch in ")]}>":
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and ch == "=":
                break
            elif depth == 0 and ch in ";\n":
                break
            i += 1
        pieces.append(code[pos : m.start()])
        pieces.append(f"{m.group(1)} {m.group(2)} ")
        pos = i
    pieces.append(code[pos:])
    return "".join(pieces)


def _find_brace_end(code: str, start: int) -> int:
    """``{`` ইনডেক্স থেকে মিলিত ``}`` — string/comment সচেতন।"""
    depth = 0
    i = start
    n = len(code)
    in_str: str | None = None
    in_line_comment = False
    in_block_comment = False
    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ("'", "\"", "`"):
            in_str = ch
            i += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _strip_interfaces(code: str) -> str:
    """``interface X … { … }`` ব্লক (multi-line, nested object) সরিয়ে ফেলি।"""
    out = code
    pattern = re.compile(
        r"(?:^|\n)[ \t]*(?:export\s+)?interface\s+" + _IDENT + r"(?:\s*<[^>\n]*>)?[^\n{]*\{"
    )
    while True:
        m = pattern.search(out)
        if not m:
            return out
        brace = out.index("{", m.start())
        end = _find_brace_end(out, brace)
        if end == -1:
            return out
        out = out[: m.start()] + "\n" + out[end + 1 :]


def _strip_object_type_aliases(code: str) -> str:
    """``type Props = { … }`` ব্লক কাটি; primitive/union alias সাধারণত-ই বাদ পড়ে।"""
    out = code
    pattern = re.compile(
        r"(?:^|\n)[ \t]*(?:export\s+)?type\s+" + _IDENT + r"(?:\s*<[^>\n]*>)?\s*=\s*\{"
    )
    while True:
        m = pattern.search(out)
        if not m:
            return out
        brace = out.index("{", m.start())
        end = _find_brace_end(out, brace)
        if end == -1:
            return out
        out = out[: m.start()] + "\n" + out[end + 1 :]


def _strip_param_types(code: str) -> str:
    """ফাংশন-প্যারামিটার / arrow-প্যারাম-এর টাইপ-অ্যানোটেশন বাদ (brace-aware)।"""
    out: list[str] = []
    i = 0
    n = len(code)
    in_str: str | None = None
    in_template = False
    while i < n:
        ch = code[i]
        if in_str or in_template:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(code[i + 1])
                i += 2
                continue
            if in_str and ch == in_str:
                in_str = None
            elif ch == "`":
                in_template = False
            i += 1
            continue
        if ch in ("'", '"'):
            in_str = ch
            out.append(ch)
            i += 1
            continue
        if ch == "`":
            in_template = True
            out.append(ch)
            i += 1
            continue
        if ch == "(" and _looks_like_param_list(code, i):
            end = _matching(code, i, "(", ")")
            if end == -1:
                out.append(ch)
                i += 1
                continue
            inner = code[i + 1 : end]
            out.append("(" + _strip_one_param_list(inner) + ")")
            i = end + 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _looks_like_param_list(code: str, idx: int) -> bool:
    """``(`` টি প্যারাম-লিস্ট কি না — পেছনের টোকেন ও পাশের কনটেক্সট দিয়ে আন্দাজ।

    বাংলা: শুধু "ফাংশন-বডি/অ্যারো শুরু হবে" এমন জায়গায় টাইপ কাটা নিরাপদ।
    ``f(a ? b : c)``-এর মতো কলে টার্নারি ``:`` ভুলবশত কাটা যাওয়া রোধে
    ``)``-এর পরের টোকেনই প্রধান সংকেত।
    """
    before = code[max(0, idx - 40) : idx].rstrip()
    if re.search(
        r"\b(?:async\s+)?function\s*\*?\s*(?:[A-Za-z_$][\w$]*)?(?:\s*<[^<>\n]*>)?$", before
    ):
        return True
    # `).` / `).` চেইন বা `if (` / `catch (` — স্টেটমেন্ট কিওয়ার্ড বাদ
    if re.search(r"(?:^|[^\w$.])(?:if|for|while|switch|catch|with)\s*$", before):
        return False
    end = _matching(code, idx, "(", ")")
    if end == -1:
        return False
    tail = code[end + 1 : end + 80].lstrip()
    if tail.startswith("=>"):
        return True
    if tail.startswith("{") and not re.match(r"^[^()]*\b(?:if|for|while|switch|catch)\b", before):
        return True
    # রিটার্ন-টাইপ সমেত ফাংশন: `function f(a): T {` / `(a): T =>` / `(a): { x: T } {`
    if re.match(r"^:\s*(?:\{|[A-Za-z_$])[\w$.<>\[\]|&\s,{}]*?(?:=>|\{)", tail):
        return True
    return False


def _matching(code: str, start: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    i = start
    in_str: str | None = None
    in_tmpl = False
    while i < len(code):
        ch = code[i]
        if in_str or in_tmpl:
            if ch == "\\":
                i += 2
                continue
            if in_str and ch == in_str:
                in_str = None
            elif ch == "`":
                in_tmpl = False
            i += 1
            continue
        if ch in ("'", '"'):
            in_str = ch
        elif ch == "`":
            in_tmpl = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _split_top_level(inner: str, sep: str = ",") -> list[tuple[str, bool]]:
    parts: list[tuple[str, bool]] = []
    buf: list[str] = []
    depth = 0
    for ch in inner:
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append(("".join(buf), True))
            buf = []
        else:
            buf.append(ch)
    if buf or inner.strip():
        parts.append(("".join(buf), False))
    return parts


def _strip_one_param_list(inner: str) -> str:
    if not inner.strip():
        return inner
    pieces = _split_top_level(inner)
    cleaned: list[str] = []
    for text, had_sep in pieces:
        piece = text
        # default value আলাদা রাখি
        default = ""
        d = _top_level_index(piece, "=")
        if d != -1:
            default = piece[d:]
            piece = piece[:d]
        # টাইপ অ্যানোটেশন কাটি (শুধু top-level `:`)
        c = _top_level_index(piece, ":")
        if c != -1:
            piece = piece[:c]
        # destructuring-এর ভেতরের টাইপ: `{ a, b }: Props` — উপরের `:` করেই কাটা হয়
        # rest/default signature টাইপ: `...args: string[]`
        cleaned.append(piece.rstrip() + default)
    result = ",".join(cleaned)
    return result if inner.strip().endswith(",") and not result.endswith(",") else result


def _top_level_index(text: str, target: str) -> int:
    depth = 0
    in_str: str | None = None
    for i, ch in enumerate(text):
        if in_str:
            if ch == in_str:
                in_str = None
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
            continue
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth -= 1
        elif ch == target and depth == 0:
            return i
    return -1


_INT_LITERAL = re.compile(r"^-?\d+$")


def _ts_enum_to_object(code: str) -> str:
    pattern = re.compile(r"(?:export\s+)?enum\s+(" + _IDENT + r")\s*\{([^{}]*)\}")

    def repl(m: re.Match[str]) -> str:
        name, body = m.group(1), m.group(2)
        entries = []
        for raw in body.split(","):
            item = raw.strip()
            if not item:
                continue
            if "=" in item:
                k, v = item.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                val = v if _INT_LITERAL.match(v) else json.dumps(v)
                entries.append(f"  {json.dumps(k)}: {val}")
            else:
                entries.append(f"  {json.dumps(item)}: {json.dumps(item)}")
        return f"const {name} = {{\n" + ",\n".join(entries) + "\n};"

    return pattern.sub(repl, code)


# ── মোডিউল রেজলিউশন ──────────────────────────────────────────────────────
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


# ── বান্ডলার ─────────────────────────────────────────────────────────────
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
    if size > MAX_BUNDLE_BYTES:
        raise PreviewBuildError(
            f"Bundle is {size // 1024} KB, over the {MAX_BUNDLE_BYTES // 1024} KB preview limit."
        )
    return BuiltPage(
        html=html_doc,
        files=sorted(normalized),
        external_deps=sorted(deps),
        warnings=warnings,
    )


def _prepare_files(files: list[PreviewFile] | list[dict[str, Any]]) -> dict[str, PreviewFile]:
    if not files:
        raise PreviewBuildError("No files supplied.")
    if len(files) > MAX_FILES:
        raise PreviewBuildError(f"Too many files (max {MAX_FILES}).")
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
        if len(data) > MAX_FILE_BYTES:
            raise PreviewBuildError(f"File too large: {path} ({len(data) // 1024} KB).")
        total += len(data)
        if total > MAX_TOTAL_BYTES:
            raise PreviewBuildError(f"Project too large (limit {MAX_TOTAL_BYTES // 1024} KB).")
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


_RUNTIME_PRELUDE = """/* SupremeAI Live Preview runtime — N modules → one IIFE (Vite-like linking) */
var __modules = Object.create(null);
var __cache = Object.create(null);
function __def(id, factory) { __modules[id] = factory; }
function __resolve(fromId, spec) {
  if (spec.charAt(0) !== '.') return spec;
  var base = fromId.split('/').slice(0, -1);
  var parts = spec.split('/');
  for (var i = 0; i < parts.length; i++) {
    var p = parts[i];
    if (p === '' || p === '.') continue;
    if (p === '..') base.pop(); else base.push(p);
  }
  return base.join('/');
}
function __find(id) {
  if (__modules[id]) return id;
  var exts = ['.tsx', '.jsx', '.ts', '.js', '.mjs', '.css'];
  for (var i = 0; i < exts.length; i++) if (__modules[id + exts[i]]) return id + exts[i];
  for (var j = 0; j < exts.length; j++) if (__modules[id + '/index' + exts[j]]) return id + '/index' + exts[j];
  return null;
}
var __extCache = Object.create(null);
function __ext(name) {
  if (__extCache[name]) return __extCache[name];
  if (name === 'react') return window.React;
  if (name === 'react-dom' || name === 'react-dom/client') return window.ReactDOM;
  if (name === 'react/jsx-runtime' || name === 'react/jsx-dev-runtime') {
    if (window.React) {
      window.ReactJSXRuntime = window.ReactJSXRuntime || {
        Fragment: window.React.Fragment,
        jsx: function (t, p, k) { p = p || {}; if (k !== undefined) p.key = k; return window.React.createElement(t, p); },
        jsxs: function (t, p, k) { p = p || {}; if (k !== undefined) p.key = k; return window.React.createElement(t, p); }
      };
      return window.ReactJSXRuntime;
    }
  }
  return undefined;
}
function __req(rawId) {
  var id = __find(rawId);
  if (!id) {
    var e = __ext(rawId);
    if (e) return e;
    console.warn('[preview] module not available:', rawId, '— using an empty stub');
    return {};
  }
  if (__cache[id]) return __cache[id].exports;
  var mod = { exports: {} };
  __cache[id] = mod;
  __modules[id](mod, mod.exports, function (spec) { return __req(__resolve(id, spec)); });
  return mod.exports;
}
"""

_IMPORT_COUNTER = [0]


def _module_link_code(
    entry: str, files: dict[str, PreviewFile]
) -> tuple[str, str, list[str]]:
    """DFS-order-এ প্রতিটি মডিউল CommonJS-স্টাইলে র্যাপ করে এক IIFE বানাই।

    returns ``(js, imported_css, warnings)``।

    বাংলা: ``_RESIDUAL_JSX`` build-এর সময় ট্র্যাক করে — প্রিকম্পাইল না হওয়া
    (Babel-নির্ভর) ফাইল থাকলে তবেই ব্রাউজারে Babel স্ক্রিপ্ট যোগ হয়।
    """
    _RESIDUAL_JSX.clear()
    order: list[str] = []
    state: dict[str, int] = {}
    warnings: list[str] = []
    css_imports: list[str] = []

    def visit(path: str) -> None:
        if state.get(path):
            return
        state[path] = 1
        f = files.get(path)
        if f is None:
            return
        if _is_css(path):
            css_imports.append(_as_text(f))
            state[path] = 2
            return
        text = _transform_module(_as_text(f), path)
        for spec in _extract_imports(text):
            if not spec.startswith((".", "/")):
                continue
            resolved = _resolve_module(
                _join_relative(path, _strip_query(spec)), files
            ) or _resolve_module(_strip_query(spec), files)
            if resolved:
                visit(resolved)
            else:
                warnings.append(f"Missing import '{spec}' in {path}")
        state[path] = 2
        order.append(path)

    visit(entry)

    parts: list[str] = [_RUNTIME_PRELUDE]
    for path in order:
        f = files[path]
        if _is_css(path):
            # CSS ইনলাইন হয়ে গেছে — import-টি যেন ভাঙা মডিউল-ওয়ার্নিং না দেয়
            parts.append(f'__def({json.dumps(path)}, function () {{ return {{}}; }});')
            continue
        raw = _as_text(f)
        code = _link_module(_transform_module(raw, path))
        if _residual_jsx(code, raw):
            _RESIDUAL_JSX.append(path)
        parts.append(
            f"/* ══ {path} ══ */\n"
            f"__def({json.dumps(path)}, function (module, exports, require) {{\n"
            f"const __m = module, __e = exports, __r = require;\n"
            f"{code}\n"
            f"}});"
        )
    # CSS ফাইলগুলো JS থেকে import হলেও (side-effect) stub-registry-তে থাকুক —
    # নাহলে ব্রাউজার-কনসোলে ভুয়া "module not available" সতর্কবার্তা ওঠে।
    for path in files:
        if _is_css(path) and f'__def({json.dumps(path)}' not in "\n".join(parts):
            parts.append(f'__def({json.dumps(path)}, function () {{ return {{}}; }});')
    parts.append(f"__req({json.dumps(entry)});")
    return "\n\n".join(parts), "\n\n".join(css_imports), warnings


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
    body_html = re.sub(r"<script[\s\S]*?</script>", "", body_html, flags=re.IGNORECASE)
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


_STANDALONE_APP_BODY = """
<div id="root"></div>
<noscript>This preview needs JavaScript enabled.</noscript>
"""


# ব্রাউজার-এরর (runtime exception / unhandled rejection) parent-এ postMessage করে —
# preview UI সেটা ব্যানারে দেখায়। কোনো user-data সার্ভারে যায় না।
_ERROR_BRIDGE = """<script>
(function () {
  function send(kind, message, stack) {
    try { parent.postMessage({ source: 'supremeai-preview', type: kind, message: String(message || ''), stack: String(stack || '').slice(0, 4000) }, '*'); } catch (e) {}
  }
  window.addEventListener('error', function (e) { send('error', e.message, e.error && e.error.stack); });
  window.addEventListener('unhandledrejection', function (e) { var r = e.reason || {}; send('error', r.message || r, r.stack); });
})();
</script>"""


# ব্রাউজার-এরর (runtime exception / unhandled rejection) parent-এ postMessage করে —
# preview UI সেটা ব্যানারে দেখায়। কোনো user-data সার্ভারে যায় না।
_ERROR_BRIDGE = """<script>
(function () {
  function send(kind, message, stack) {
    try { parent.postMessage({ source: 'supremeai-preview', type: kind, message: String(message || ''), stack: String(stack || '').slice(0, 4000) }, '*'); } catch (e) {}
  }
  window.addEventListener('error', function (e) { send('error', e.message, e.error && e.error.stack); });
  window.addEventListener('unhandledrejection', function (e) { var r = e.reason || {}; send('error', r.message || r, r.stack); });
})();
</script>"""

# বাংলা: বান্ডল সাধারণত ইতিমধ্যেই কম্পাইল করা (সার্ভারে JSX precompile) — তাই
# এখানে Babel কেবল *ব্যাকআপ*। ``window.Babel`` না থাকলে সাদা স্ক্রিন নয়, স্পষ্ট
# বার্তা; আর হোস্ট যদি self-heal দেয় (``__SUPREMEAI_SELF_HEAL__``) সেটি চালাই।
_COMPILE_BOOT = """
<script>
(function () {
  var SRC_ID = 'supremeai-preview-source';
  function fail(title, detail) {
    var host = document.getElementById('supremeai-compile-error');
    if (!host) {
      host = document.createElement('div');
      host.id = 'supremeai-compile-error';
      host.setAttribute('style', 'position:relative;margin:0;padding:22px 24px;font:14px/1.6 ui-sans-serif,system-ui,sans-serif;color:#fecdd3;background:#1f1013;border-bottom:1px solid #7f1d1d26;');
      document.body.insertBefore(host, document.body.firstChild);
    }
    host.textContent = '';
    var h = document.createElement('strong');
    h.textContent = title;
    h.style.display = 'block';
    h.style.color = '#fda4af';
    var pre = document.createElement('pre');
    pre.textContent = detail;
    pre.style.cssText = 'margin:8px 0 0;white-space:pre-wrap;font:12px/1.55 ui-monospace,SFMono-Regular,Menlo,monospace;color:#fca5a5;';
    host.appendChild(h);
    host.appendChild(pre);
    try { parent.postMessage({ source: 'supremeai-preview', type: 'build-error', message: title + '\\n' + detail }, '*'); } catch (e) {}
  }
  function compile() {
    var node = document.getElementById(SRC_ID);
    if (!node) return;
    var code = node.textContent || '';
    var needsJsx = /<[A-Za-z][\\w.:-]*(\\s|\\/?>)/.test(code);
    if (!needsJsx) { (0, eval)(code); return; }
    if (!window.Babel) {
      if (window.__SUPREMEAI_SELF_HEAL__) { window.__SUPREMEAI_SELF_HEAL__(); return; }
      fail('JSX compiler unavailable', 'This preview needs @babel/standalone from unpkg.com but it could not load (offline or blocked). Rebuild the preview while online, or ask for a fully compiled build.');
      return;
    }
    try {
      var out = window.Babel.transform(code, {
        presets: [['react', { runtime: 'classic' }]],
        filename: 'preview.jsx',
        sourceType: 'script',
        retainLines: true
      }).code;
      (0, eval)(out);
    } catch (err) {
      fail('This project does not compile yet', (err && err.message) || String(err));
    }
  }
  function start() {
    try { compile(); } catch (err) {
      fail('Runtime error while starting the preview', (err && err.message) || String(err));
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
</script>
"""


def _script_safe(code: str) -> str:
    """``</script>`` যেন ইনলাইন স্ক্রিপ্ট-ব্লক আগেই বন্ধ না করে দেয়।"""
    return code.replace("</script", "<\\/script")


def _document(
    *,
    title: str,
    head_extra: str,
    style: str,
    body: str,
    script: str,
    warnings: list[str],
) -> str:
    # বাংলা: self-contained বিল্ডে (সার্ভারে JSX precompile) Babel লাগেই না —
    # ৫ MB CDN ডাউনলোড বাদ। শুধু precompile-ব্যর্থ ফাইল থাকলে (fail-soft) বা
    # operator ইচ্ছাকৃতভাবে বন্ধ করলে ব্যাকআপ হিসেবে দিই।
    babel_tag = ""
    if script and (_RESIDUAL_JSX or not PREVIEW_SELF_CONTAINED):
        babel_tag = (
            f'<script src="{BABEL_CDN["url"]}" integrity="{BABEL_CDN["integrity"]}" '
            'crossorigin="anonymous"></script>'
        )
    source_block = (
        f'<script type="text/plain" id="supremeai-preview-source">{_script_safe(script)}</script>'
        if script
        else ""
    )
    boot = _COMPILE_BOOT if script else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(title)}</title>
<script>window.__SUPREMEAI_PREVIEW__ = true;</script>
{head_extra}
{babel_tag}
<style>
{style}
</style>
</head>
<body>
{body}
{_ERROR_BRIDGE}
{source_block}
{boot}
</body>
</html>
"""


def render_error_page(message: str, *, title: str = "Preview unavailable") -> str:
    """আনন্দদায়ক, নিরাপদ এরর-পেজ (ইউজারের কোড/stack লিক করে না)।"""
    safe = html.escape(message)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(title)}</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin:0; min-height:100vh; display:grid; place-items:center;
    font:15px/1.6 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;
    background:radial-gradient(120% 120% at 50% 0%,#111827 0%,#0b0f17 60%); color:#e5e7eb; }}
  .card {{ max-width:520px; padding:28px 30px; border-radius:16px; background:#111827cc;
    border:1px solid #ffffff14; box-shadow:0 20px 60px #0008; }}
  .dot {{ width:9px; height:9px; border-radius:99px; background:#f59e0b; display:inline-block; margin-right:8px; }}
  h1 {{ font-size:17px; margin:0 0 10px; letter-spacing:-.01em; }}
  p {{ margin:0; color:#9ca3af; }}
  code {{ background:#0b1220; border:1px solid #ffffff14; padding:2px 6px; border-radius:6px; color:#cbd5e1; }}
</style></head>
<body><div class="card"><h1><span class="dot"></span>{html.escape(title)}</h1>
<p>{safe}</p></div></body></html>"""


__all__ = [
    "BuiltPage",
    "PreviewBuildError",
    "PreviewFile",
    "build_preview",
    "render_error_page",
]
