"""ফাংশন-প্যারাম ও ভ্যারিয়েবল টাইপ-অ্যানোটেশন সরানোর হেল্পার।

বাংলা: ``(a: string, b: number = 2)`` → ``(a, b= 2)``। ভেতরের object-type
(``{ name: string }``) নষ্ট না করে কেবল *টপ-লেভেল* ``:``-এ কাটা হয়, তাই
destructuring ও default-মান অটুট থাকে।
"""

from __future__ import annotations

import re

from core.services.preview.ts_braces import _find_brace_end

__all__ = [
    "_matching",
    "_split_top_level",
    "_strip_one_param_list",
    "_strip_param_types",
    "_top_level_index",
]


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


