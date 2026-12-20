"""Utility → CSS declarations (variant ছাড়া) — একক এন্ট্রি-পয়েন্ট।

বাংলা মন্তব্য: ফাংশন-বাজেট (≤120 লাইন) রাখতে পরিবারগুলো ভাগ করা —
:mod:`.tailwind_simple` (সহজ লুকআপ), :mod:`.tailwind_families` (grid/spacing/
size/color), :mod:`.tailwind_values` (রং/অ্যালফা/ভ্যালু)। এখানে কেবল ক্রম-নিয়ন্ত্রণ:
কোন পরিবার আগে দেখা হবে সেটাই আচরণ নির্ধারণ করে।
"""

from __future__ import annotations

import re

from core.services.tailwind_constants import _BREAKPOINTS
from core.services.tailwind_families import (
    _decls_colors,
    _decls_dims,
    _decls_grid,
    _decls_spacing,
)
from core.services.tailwind_simple import _SIMPLE
from core.services.tailwind_values import (  # noqa: F401 — public surface
    _alpha,
    _arbitrary_value,
    _cls,
    _color_value,
    _is_arbitrary,
    _size_value,
    _split_alpha,
    _variant_wrap,
)

__all__ = ["_decls_for", "_variant_wrap"]


def _decls_for(cls: str) -> dict[str, str] | None:
    """একটি বেস-ইউটিলিটি → declarations (variant ছাড়া)।

    বাংলা: ক্রম গুরুত্বপূর্ণ — ``border-t-white`` (side) জেনেরিক
    ``border-<color>``-এর আগে, नইলে আগেরটা কখনো মিলত না।
    """
    if cls in _SIMPLE and _SIMPLE[cls]:
        return dict(_SIMPLE[cls])
    for family in (_decls_grid, _decls_spacing, _decls_dims, _decls_colors):
        found = family(cls)
        if found:
            return found
    return None
