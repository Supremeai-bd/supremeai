"""Utility-টোকেনের মান-রূপান্তর: রং, অ্যালফা, স্পেসিং-ভ্যালু, selector-escape।

বাংলা: :mod:`core.services.tailwind_decls` ও :mod:`core.services.tailwind_families`
দুটোই এই ভ্যালু-হেল্পারগুলো ব্যবহার করে; তাই আলাদা ফাইলে রাখা (সাইক্লিক-ইমপোর্ট
এড়াতে পরিবারগুলো এখান থেকেই ইমপোর্ট করে, decls নয়)।
"""

from __future__ import annotations

import re

from core.services.tailwind_constants import _BREAKPOINTS
from core.services.tailwind_tokens import _COLORS, _SPACING

def _cls(selector: str) -> str:
    return "." + re.sub(r"([^\w-])", r"\\\1", selector)


def _variant_wrap(cls: str, variants: list[str]) -> str | None:
    """Build nested selector/media wrapper for prefixed utilities."""
    selector = _cls(cls)
    media: list[str] = []
    dark = False
    pseudo: list[str] = []
    for v in variants:
        if v in _BREAKPOINTS:
            media.append(f"(min-width:{_BREAKPOINTS[v]})")
        elif v == "dark":
            dark = True
        elif v == "group-hover":
            selector = f".group:hover {selector}"
        elif v in ("hover", "focus", "focus-within", "focus-visible", "active", "disabled", "first", "last", "odd", "even", "placeholder"):
            pseudo.append(v)
    if dark:
        media.append("(prefers-color-scheme:dark)")
    if pseudo:
        if "disabled" in pseudo:
            selector += ":disabled"
        for p in [p for p in pseudo if p != "disabled"]:
            # placeholder: একটি pseudo-*element* — `::placeholder`
            selector += "::placeholder" if p == "placeholder" else f":{p}"
    return selector, " and ".join(media) if media else None  # type: ignore[return-value]


def _color_value(token: str) -> str | None:
    if token in _COLORS:
        return _COLORS[token]
    m = re.match(r"^\[(.+)\]$", token)
    if m:
        return m.group(1)
    return None


def _alpha(color: str, alpha_token: str) -> str:
    try:
        pct = float(alpha_token)
    except ValueError:
        return color
    if color.startswith("#") and len(color) == 7:
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        return f"rgb({r} {g} {b} / {round(pct)}%)"
    return color


def _split_alpha(token: str) -> tuple[str, str | None]:
    if token.startswith("[") and token.endswith("]"):
        return token, None
    m = re.match(r"^(.+)/(\d{1,3}|\[[^\]]+\])$", token)
    if m:
        return m.group(1), m.group(2).strip("[]")
    return token, None


def _cls(selector: str) -> str:
    return "." + re.sub(r"([^\w-])", r"\\\1", selector)


def _variant_wrap(cls: str, variants: list[str]) -> str | None:
    """Build nested selector/media wrapper for prefixed utilities."""
    selector = _cls(cls)
    media: list[str] = []
    dark = False
    pseudo: list[str] = []
    for v in variants:
        if v in _BREAKPOINTS:
            media.append(f"(min-width:{_BREAKPOINTS[v]})")
        elif v == "dark":
            dark = True
        elif v == "group-hover":
            selector = f".group:hover {selector}"
        elif v in ("hover", "focus", "focus-within", "focus-visible", "active", "disabled", "first", "last", "odd", "even", "placeholder"):
            pseudo.append(v)
    if dark:
        media.append("(prefers-color-scheme:dark)")
    if pseudo:
        if "disabled" in pseudo:
            selector += ":disabled"
        for p in [p for p in pseudo if p != "disabled"]:
            # placeholder: একটি pseudo-*element* — `::placeholder`
            selector += "::placeholder" if p == "placeholder" else f":{p}"
    return selector, " and ".join(media) if media else None  # type: ignore[return-value]


def _color_value(token: str) -> str | None:
    if token in _COLORS:
        return _COLORS[token]
    m = re.match(r"^\[(.+)\]$", token)
    if m:
        return m.group(1)
    return None


def _alpha(color: str, alpha_token: str) -> str:
    try:
        pct = float(alpha_token)
    except ValueError:
        return color
    if color.startswith("#") and len(color) == 7:
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        return f"rgb({r} {g} {b} / {round(pct)}%)"
    return color


def _split_alpha(token: str) -> tuple[str, str | None]:
    if token.startswith("[") and token.endswith("]"):
        return token, None
    m = re.match(r"^(.+)/(\d{1,3}|\[[^\]]+\])$", token)
    if m:
        return m.group(1), m.group(2).strip("[]")
    return token, None




def _is_arbitrary(token: str) -> bool:
    return token.startswith("[") and token.endswith("]")


def _arbitrary_value(token: str) -> str | None:
    if _is_arbitrary(token):
        return token[1:-1].replace("_", " ")
    return None


def _size_value(tok: str) -> str | None:
    if tok in ("full", "screen", "auto", "min", "max", "fit"):
        return {"full": "100%", "screen": "100vw", "auto": "auto", "min": "min-content",
                "max": "max-content", "fit": "fit-content"}[tok]
    if tok in _SPACING:
        return _SPACING[tok]
    if re.match(r"^\d+/\d+$", tok):
        a, b = tok.split("/")
        return f"{round(int(a) / int(b) * 100, 4)}%"
    m = re.match(r"^(\d+(?:\.\d+)?)(px|rem|em|%|vh|vw)?$", tok)
    if m:
        return f"{m.group(1)}{m.group(2) or 'rem'}"
    return _arbitrary_value(tok)
