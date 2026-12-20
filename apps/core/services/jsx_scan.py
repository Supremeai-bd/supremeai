"""JSX স্ক্যানার — string/template/comment skip ও ব্রেস-ম্যাচিং।

বাংলা মন্তব্য: ``jsx_precompiler``-এর ভেতরের টোকেনাইজার-প্রিমিটিভগুলো এখানে;
পার্সার (:mod:`core.services.jsx_elements`) শুধু এগুলো ব্যবহার করে।
আলাদা মডিউল রাখার কারণ: ফাইল-সাইজ বাজেট (≤300 লাইন) ও একক-দায়িত্ব।
"""

from __future__ import annotations

import re

from core.services.jsx_errors import JSXTransformError

__all__ = ["_balanced", "_skip_comment", "_skip_string", "_skip_template"]


def _skip_string(src: str, i: int) -> int:
    """``i`` একটি quote-এ; ক্লোজিং quote-এর পরে ইনডেক্স ফেরত।"""
    quote = src[i]
    i += 1
    while i < len(src):
        ch = src[i]
        if ch == "\\":
            i += 2
            continue
        if ch == quote:
            return i + 1
        i += 1
    raise JSXTransformError("unterminated string literal")


def _skip_template(src: str, i: int) -> int:
    """template-literal স্কিপ (``${...}``-এর ভেতরে নতুন expression-ও)।"""
    i += 1
    depth = 0
    while i < len(src):
        ch = src[i]
        if ch == "\\":
            i += 2
            continue
        if depth == 0 and ch == "`":
            return i + 1
        if src.startswith("${", i):
            depth += 1
            i += 2
            continue
        if depth and ch == "}":
            depth -= 1
        i += 1
    raise JSXTransformError("unterminated template literal")


def _skip_comment(src: str, i: int) -> int:
    if src.startswith("//", i):
        end = src.find("\n", i)
        return len(src) if end < 0 else end
    if src.startswith("/*", i):
        end = src.find("*/", i + 2)
        if end < 0:
            raise JSXTransformError("unterminated block comment")
        return end + 2
    return i


def _balanced(src: str, i: int, open_ch: str, close_ch: str) -> int:
    """``src[i] == open_ch``; ম্যাচিং ``close_ch``-এর পরে ইনডেক্স।"""
    depth = 0
    while i < len(src):
        ch = src[i]
        if ch in "\"'":
            i = _skip_string(src, i)
            continue
        if ch == "`":
            i = _skip_template(src, i)
            continue
        if ch == "/" and src.startswith(("//", "/*"), i):
            i = _skip_comment(src, i)
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise JSXTransformError(f"unbalanced {open_ch}{close_ch}")


