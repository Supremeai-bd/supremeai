"""JSX → ``React.createElement`` — precompile at build time (no browser Babel).

বাংলা মন্তব্য (ফাইল-বাজেট): আগে এখানেই পুরো ট্রান্সফর্মার ছিল (~৩৬০ লাইন)।
এখন তিনটি ছোট মডিউলে ভাগ করা — পাবলিক API অপরিবর্তিত:

* :mod:`.jsx_errors`   — :class:`JSXTransformError` + regex টেবিল
* :mod:`.jsx_scan`     — string/template/comment skip ও ব্রেস-ম্যাচিং
* :mod:`.jsx_elements` — element/fragment/props/children পার্সার
* এই ফাইল              — :func:`precompile_jsx` (``_scan`` এখন :mod:`.jsx_elements`-এ, #1969)

নীতি আগের মতোই: যা স্ক্যানার বোঝে না, তাতে ব্যর্থ হয়ে **fail-soft**
(:class:`JSXTransformError`) — কল-সাইট তখন আসল সোর্স রাখে ও ব্রাউজার-Babel
ব্যাকআপ ব্যবহার করে।
"""

from __future__ import annotations

from core.services.jsx_errors import JSXTransformError
from core.services.jsx_elements import (  # noqa: F401  (back-compat)
    _jsx_starts_here,
    _parse_jsx,
    _scan,
    _try_element_at,
)

__all__ = ["JSXTransformError", "precompile_jsx"]


def precompile_jsx(source: str) -> str:
    """সোর্সের প্রতিটি JSX এক্সপ্রেশন → ``React.createElement(...)``।

    ব্যর্থ হলে :class:`JSXTransformError` — কল-সাইট তখন আসল সোর্সই রাখে।
    """
    return _scan(source)
