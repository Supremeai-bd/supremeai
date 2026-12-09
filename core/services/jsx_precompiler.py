"""JSX → ``React.createElement`` — precompile at build time (no browser Babel).

বাংলা মন্তব্য (ফাইল-বাজেট): আগে এখানেই পুরো ট্রান্সফর্মার ছিল (~৩৬০ লাইন)।
এখন তিনটি ছোট মডিউলে ভাগ করা — পাবলিক API অপরিবর্তিত:

* :mod:`.jsx_errors`   — :class:`JSXTransformError` + regex টেবিল
* :mod:`.jsx_scan`     — string/template/comment skip ও ব্রেস-ম্যাচিং
* :mod:`.jsx_elements` — element/fragment/props/children পার্সার
* এই ফাইল              — ``_scan`` (টপ-লেভেল চালক) ও :func:`precompile_jsx`

নীতি আগের মতোই: যা স্ক্যানার বোঝে না, তাতে ব্যর্থ হয়ে **fail-soft**
(:class:`JSXTransformError`) — কল-সাইট তখন আসল সোর্স রাখে ও ব্রাউজার-Babel
ব্যাকআপ ব্যবহার করে।
"""

from __future__ import annotations

from core.services.jsx_errors import JSXTransformError
from core.services.jsx_elements import _parse_jsx, _try_element_at  # noqa: F401  (back-compat)
from core.services.jsx_scan import _skip_comment, _skip_string, _skip_template

__all__ = ["JSXTransformError", "precompile_jsx"]


def precompile_jsx(source: str) -> str:
    """সোর্সের প্রতিটি JSX এক্সপ্রেশন → ``React.createElement(...)``।

    ব্যর্থ হলে :class:`JSXTransformError` — কল-সাইট তখন আসল সোর্সই রাখে।
    """
    return _scan(source)


def _jsx_starts_here(src: str, i: int) -> bool:
    """``<``-এর আগের টোকেন দেখে বোঝা যায় এটি JSX, কম্পারিজন নয়।"""
    j = i - 1
    while j >= 0 and src[j] in " \t\r\n":
        j -= 1
    if j < 0:
        return True
    if src[j] in "([{,;=>:&|?!":
        return True
    return src[max(0, j - 5) : j + 1] == "return"


def _scan(source: str) -> str:
    if "<" not in source:
        return source
    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        if ch in "\"'":
            end = _skip_string(source, i)
            out.append(source[i:end])
            i = end
            continue
        if ch == "`":
            end = _skip_template(source, i)
            out.append(source[i:end])
            i = end
            continue
        if ch == "/" and source.startswith(("//", "/*"), i):
            end = _skip_comment(source, i)
            out.append(source[i:end])
            i = end
            continue
        if ch == "<":
            # ``return <App />``, ``x = <App/>``, ``(<div/>)`` — সবই চলে।
            # তবে ``a << b``, ``x <= y``, ``a<b`` (JSX নয়) বাদ যাবে।
            parsed = _try_element_at(source, i) if _jsx_starts_here(source, i) else None
            if parsed is not None:
                code, i = parsed
                out.append(code)
                continue
        out.append(ch)
        i += 1
    return "".join(out)


#: ``<>`` naive checker নয় — টোকেনাইজারই ঠিক করে; তাই আলাদা ফাংশন দরকার নেই।
