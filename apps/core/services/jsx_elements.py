"""JSX এলিমেন্ট-পার্সার — element/fragment/props/children → ``createElement``।.

বাংলা মন্তব্য: টোকেনাইজার-প্রিমিটিভ (:mod:`core.services.jsx_scan`) আলাদা রাখা
হয়েছে সাইজ-বাজেটের কারণে; এখানে কেবল এলিমেন্ট-গ্রামার।
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from core.services.jsx_errors import _ATTR_NAME_RE, _IDENT_RE, _JSX_NAME_RE, _WS_RE
from core.services.jsx_errors import JSXTransformError
from core.services.jsx_scan import _balanced, _skip_comment, _skip_string, _skip_template

__all__ = ["_create_element", "_parse_children", "_parse_jsx", "_parse_props", "_try_element_at"]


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
    """টপ-লেভেল চালক (স্ক্যানার)।

    বাংলা: আগে এটি প্রিকম্পাইলার মডিউলে ছিল এবং এই মডিউল সেটি lazy-import
    করত — ফলে ``elements ↔ precompiler`` import cycle (#1969)। এখন
    ইমপ্লিমেন্টেশন নিজেই এখানে; প্রিকম্পাইলার শুধু এখান থেকে import করে
    (একদিকের তীর, কোনো সাইকেল নেই)।
    """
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


def _create_element(tag: str, props: list[str], children: list[str]) -> str:
    if tag == "":
        callee = "React.Fragment"
    elif tag[0].isupper() or "." in tag or ":" in tag:
        callee = tag
    elif tag[0].islower():
        callee = repr(tag)
    else:
        raise JSXTransformError(f"dynamic tag {tag!r} is not supported")
    props_src = "{" + ", ".join(props) + "}" if props else "null"
    parts = [callee, props_src, *children]
    return "React.createElement(" + ", ".join(parts) + ")"


def _prop_key(name: str) -> str:
    """বৈধ JS identifier হলে যেমন-তেমন, নাহলে quoted key (``"data-x"``)।"""
    return name if _IDENT_RE.match(name) else '"' + name.replace('"', '\\"') + '"'


def _parse_props(src: str, i: int) -> tuple[list[str], int]:
    """``attrs`` → ``["key: value", ...]``; ``i`` প্রথম non-space attr-এ।"""
    props: list[str] = []
    seen = set()
    while i < len(src):
        i = _WS_RE.match(src, i).end()  # type: ignore[union-attr]
        if i >= len(src):
            break
        if src.startswith("/>", i) or src[i] == ">":
            break
        if src.startswith("{...", i):
            end = _balanced(src, i, "{", "}")
            inner = src[i + 4 : end - 1].strip()
            if not inner:
                raise JSXTransformError("empty spread")
            props.append("..." + _scan(inner))
            i = end
            continue
        m = _ATTR_NAME_RE.match(src, i)
        if not m:
            raise JSXTransformError(f"bad attribute at {src[i:i + 24]!r}")
        name = m.group(0)
        i = m.end()
        i = _WS_RE.match(src, i).end()  # type: ignore[union-attr]
        if i < len(src) and src[i] == "=":
            i += 1
            i = _WS_RE.match(src, i).end()  # type: ignore[union-attr]
            if i >= len(src):
                raise JSXTransformError("attribute without a value")
            ch = src[i]
            if ch in "\"'":
                # JSX string literal — HTML-entity decode নয় (প্রিভিউতে দরকার নেই)
                end = _skip_string(src, i)
                raw = src[i + 1 : end - 1].replace("\\", "\\\\").replace('"', '\\"')
                value = '"' + raw.replace("\n", " ") + '"'
                i = end
            elif ch == "{":
                end = _balanced(src, i, "{", "}")
                value = "(" + _scan(src[i + 1 : end - 1]).strip() + ")"
                i = end
            elif ch == "<":
                value, i = _parse_jsx(src, i)
            else:
                raise JSXTransformError(f"bad attribute value at {src[i:i + 24]!r}")
            # JS object key: `data-*`/`aria-*`/`xlink:href` অবৈধ unquoted key
            key = "key" if name == "key" else name
            if key in seen:
                props = [p for p in props if not p.startswith(key + ":")]
            seen.add(key)
            props.append(f"{_prop_key(key)}: {value}")
            continue
        props.append(f"{_prop_key(name)}: true")
        seen.add(name)
    return props, i


def _parse_jsx(src: str, i: int) -> tuple[str, int]:
    """``src[i] == '<'``; একটি JSX নোড পার্স করে (code, next_index)।"""
    i += 1
    if i < len(src) and src[i] == ">":
        # fragment: <></>
        children, i = _parse_children(src, i + 1, fragment=True)
        return _create_element("", [], children), i
    m = _JSX_NAME_RE.match(src, i)
    if not m:
        raise JSXTransformError(f"bad tag at {src[i:i + 24]!r}")
    tag = m.group(0)
    props, i = _parse_props(src, m.end())
    if src.startswith("/>", i):
        return _create_element(tag, props, []), i + 2
    if i >= len(src) or src[i] != ">":
        raise JSXTransformError(f"expected '>' for <{tag}>")
    children, i = _parse_children(src, i + 1, fragment=False)
    return _create_element(tag, props, children), i


def _parse_children(src: str, i: int, *, fragment: bool) -> tuple[list[str], int]:
    children: list[str] = []
    text: list[str] = []

    def flush_text() -> None:
        if not text:
            return
        joined = " ".join("".join(text).split())
        text.clear()
        if joined:
            children.append(_quote_js_string(joined))

    while i < len(src):
        ch = src[i]
        if ch == "<":
            flush_text()
            if src.startswith("</", i):
                end = src.find(">", i)
                if end < 0:
                    raise JSXTransformError("unterminated closing tag")
                return children, end + 1
            node, i = _parse_jsx(src, i)
            children.append(node)
            continue
        if ch == "{":
            end = _balanced(src, i, "{", "}")
            inner = src[i + 1 : end - 1]
            # JSX comment {/* ... */} → বাদ
            stripped = inner.strip()
            if stripped.startswith("/*") and stripped.endswith("*/"):
                i = end
                continue
            flush_text()
            # ভেতরের JSX-ও রূপান্তরিত হতে হবে (``cond && <B/>``, ``map(... =><li/>)``)
            compact = _scan(stripped).strip()
            if compact:
                children.append("(" + " ".join(compact.split()) + ")")
            i = end
            continue
        text.append(ch)
        i += 1
    if fragment:
        raise JSXTransformError("unterminated fragment")
    raise JSXTransformError("unterminated element")


def _quote_js_string(value: str) -> str:
    out = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return '"' + out + '"'


def _try_element_at(src: str, i: int):
    """``src[i]`` '<' — JSX element হলে ``(code, next_i)``; নাহলে ``None``।

    বাংলা: ``a < b`` বা ``i < n`` কম্পারিজন JSX নয়। তাই ট্যাগ-নামের পরে কেবল
    whitespace / ``>`` / ``/`` / attr-নাম শুরু হলেই JSX ধরি; আর ``<=``/``<<``
    সরাসরি বাদ।
    """
    j = i + 1
    if j < len(src) and src[j] in "=<":
        return None
    if j < len(src) and src[j] == ">":
        try:
            return _parse_jsx(src, i)
        except JSXTransformError:
            return None
    m = _JSX_NAME_RE.match(src, j)
    if not m:
        return None
    k = m.end()
    if k < len(src) and not (src[k] in " \t\r\n>/{"):
        return None
    try:
        return _parse_jsx(src, i)
    except JSXTransformError:
        return None
