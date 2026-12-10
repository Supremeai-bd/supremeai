"""JSX ট্রান্সফর্মের এরর-টাইপ ও ছোট রেজেক্স-টেবিল।

বাংলা মন্তব্য: স্ক্যানার/পার্সার দুটোই এই মডিউলের regex ব্যবহার করে, তাই
সাইক্লিক-ইমপোর্ট এড়াতে আলাদা রাখা (স্ক্যানার → এরর শুধু এক-মুখী)।
"""

from __future__ import annotations

import re

from dataclasses import dataclass

__all__ = [
    "JSXTransformError",
    "_ATTR_NAME_RE",
    "_IDENT_RE",
    "_JSX_NAME_RE",
    "_WS_RE",
]


class JSXTransformError(ValueError):
    """এই কনস্ট্রাকশন আমাদের সীমিত স্ক্যানার বোঝে না — ব্রাউজার-Babel-এ ফিরে যাও।"""


@dataclass
class _Frame:
    kind: str  # "element" | "fragment"
    tag: str = ""
    props: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.props is None:
            self.props = []


_JSX_NAME_RE = re.compile(r"[A-Za-z_$][\w$]*(?:[:.][A-Za-z_$][\w$]*)*")
_ATTR_NAME_RE = re.compile(r"[A-Za-z_$][\w$:-]*")
_IDENT_RE = re.compile(r"^[A-Za-z_$][\w$]*$")
_WS_RE = re.compile(r"\s*")
