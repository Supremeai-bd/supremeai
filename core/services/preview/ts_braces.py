"""TS স্ট্রিপারের ব্রেস-ম্যাচিং প্রিমিটিভ (string/comment সচেতন)।

বাংলা: ``{``…``}`` মেলানোর সময় string/template/comment ভেতরের ব্রেস গোনা হয় না —
এই ভুলেই আগে multi-line টাইপ-বডি orphan হয়ে যেত। ডিক্লারেশন ও প্যারাম —
দুই স্ট্রিপারই এই একটি ফাংশন ব্যবহার করে।
"""

from __future__ import annotations

__all__ = ["_find_brace_end"]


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
