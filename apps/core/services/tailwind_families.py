"""Utility-পরিবার: grid / spacing / size / color → CSS declarations।

বাংলা মন্তব্য: :func:`core.services.tailwind_decls._decls_for`-এর লম্বা
``if``-চেইনগুলো এখানে ছোট ছোট ফাংশনে ভাগ করা — প্রতিটি *পরিবার* এক জায়গায়
(কে কী সাপোর্ট করে পড়তেই বোঝা যায়), আর ফাংশন-দৈর্ঘ্য-বাজেটও মানা যায়।
কোনো পরিবার না মিললে ``None`` — কলার পরের পরিবার চেষ্টা করে।
"""

from __future__ import annotations

import re

from core.services.tailwind_tokens import _ANIMATIONS, _BORDER_STYLES, _FONT_SIZES, _SPACING
from core.services.tailwind_values import (
    _alpha,
    _arbitrary_value,
    _color_value,
    _is_arbitrary,
    _size_value,
    _split_alpha,
)

__all__ = ["_decls_colors", "_decls_dims", "_decls_grid", "_decls_spacing"]


def _decls_grid(cls: str) -> dict[str, str] | None:
    # ── grid template
    m = re.match(r"^grid-cols-(\d{1,2})$", cls)
    if m:
        return {"grid-template-columns": f"repeat({m.group(1)},minmax(0,1fr))"}
    m = re.match(r"^col-span-(\d{1,2}|full)$", cls)
    if m:
        v = m.group(1)
        return {"grid-column": f"span {v} / span {v}"} if v != "full" else {"grid-column": "1 / -1"}
    m = re.match(r"^auto-rows-(min|max|fr)$", cls)
    if m:
        unit = {"min": "min-content", "max": "max-content", "fr": "minmax(0,1fr)"}[m.group(1)]
        return {"grid-auto-rows": unit}
    m = re.match(r"^grid-rows-(\d{1,2})$", cls)
    if m:
        return {"grid-template-rows": f"repeat({m.group(1)},minmax(0,1fr))"}


def _decls_spacing(cls: str) -> dict[str, str] | None:
    # ── spacing family: p, px, py, pt, pr, pb, pl, m, mx, my, ..., gap
    m = re.match(r"^(p|px|py|pt|pr|pb|pl|ps|pe|m|mx|my|mt|mr|mb|ml|ms|me|gap|gap-x|gap-y)-(.+)$", cls)
    if m and (m.group(2) in _SPACING or m.group(2) == "auto" or _is_arbitrary(m.group(2))):
        kind, tok = m.group(1), m.group(2)  # type: ignore[union-attr]
        if tok == "auto":
            # ``mt-auto`` / ``mx-auto`` — Tailwind-এর আদর্শ centering-ট্রিক
            # (``p-auto`` বৈধ নয় — padding auto হতে পারে না)
            if kind.startswith("p"):
                return None
            val = "auto"
        else:
            val = _SPACING.get(tok) or _arbitrary_value(tok)
        if val is None:
            return None
        if kind == "gap":
            return {"gap": val}
        if kind == "gap-x":
            return {"column-gap": val}
        if kind == "gap-y":
            return {"row-gap": val}
        prop = "padding" if kind.startswith("p") else "margin"
        side_map = {"x": ("left", "right"), "y": ("top", "bottom"), "t": ("top",), "r": ("right",),
                    "b": ("bottom",), "l": ("left",), "s": ("inline-start",), "e": ("inline-end",)}
        suffix = kind[1:]
        if not suffix:
            return {prop: val}
        out = {}
        for side in side_map[suffix]:
            if side.startswith("inline"):
                out[f"margin-{side}" if prop == "margin" else f"padding-{side}"] = val
            else:
                out[f"{prop}-{side}"] = val
        return out

    # ── space-x / space-y (simplified: margin on children)
    m = re.match(r"^space-([xy])-(.+)$", cls)
    if m:
        tok = m.group(2)
        val = _SPACING.get(tok) or _arbitrary_value(tok)
        if val is None:
            return None
        axis = "right" if m.group(1) == "x" else "bottom"
        return {"__child_margin": f"margin-{axis}:{val}", "__child_selector": "> :not([hidden]) ~ :not([hidden])"}  # type: ignore[dict-item]


def _decls_dims(cls: str) -> dict[str, str] | None:
    # ── width / height / inset / z / opacity numeric
    m = re.match(r"^(w|h|min-w|min-h|max-w|max-h|size)-(.+)$", cls)
    if m:
        kind, tok = m.group(1), m.group(2)
        val = _size_value(tok)
        if val is None:
            return None
        prop = {"w": "width", "h": "height", "min-w": "min-width", "min-h": "min-height",
                "max-w": "max-width", "max-h": "max-height", "size": "inline-size"}[kind]
        return {"width": val, "height": val} if kind == "size" else {prop: val}

    m = re.match(r"^(top|right|bottom|left|inset|inset-x|inset-y)-(.+)$", cls)
    if m:
        val = _size_value(m.group(2))
        if val is None:
            return None
        kind = m.group(1)
        if kind in ("inset", "inset-x", "inset-y"):
            sides = {"inset": ("top", "right", "bottom", "left"), "inset-x": ("left", "right"),
                     "inset-y": ("top", "bottom")}[kind]
            return {s: val for s in sides}
        return {kind: val}

    m = re.match(r"^z-(\d{1,3}|auto)$", cls)
    if m:
        return {"z-index": m.group(1)}

    m = re.match(r"^text-(xs|sm|base|lg|xl|2xl|3xl|4xl|5xl|6xl|7xl|8xl|9xl)$", cls)
    if m:
        size, lh = _FONT_SIZES[m.group(1)]
        return {"font-size": size, "line-height": lh}

    m = re.match(r"^leading-(.+)$", cls)
    if m:
        num = _arbitrary_value(m.group(1))
        if num:
            return {"line-height": num}

    # ── border style
    if cls in _BORDER_STYLES:
        return {"border-style": _BORDER_STYLES[cls]}

    # ── animation (spinner / skeleton)
    if cls in _ANIMATIONS:
        return {"animation": _ANIMATIONS[cls]}

    # ── border sides (``border-t-white``) — জেনেরিক ``border-<color>``-এর আগে
    m = re.match(r"^border-([trblxy])-(.+)$", cls)
    if m:
        color = _color_value(m.group(2))
        if color:
            side = {"t": "top", "r": "right", "b": "bottom", "l": "left", "x": "x", "y": "y"}[m.group(1)]
            if side in ("x", "y"):
                return {f"border-{side}-color": color}
            return {f"border-{side}-color": color}


def _decls_colors(cls: str) -> dict[str, str] | None:
    # ── colors: text / bg / border / ring / fill
    for prefix, prop in (("text", "color"), ("bg", "background-color"),
                         ("border", "border-color"), ("ring", "box-shadow"), ("fill", "fill")):
        if cls.startswith(prefix + "-"):
            tok = cls[len(prefix) + 1 :]
            if prefix == "bg" and tok.startswith("gradient-to-"):
                direction = tok.replace("gradient-to-", "")
                deg = {"r": "90deg", "l": "270deg", "t": "0deg", "b": "180deg",
                       "tr": "45deg", "tl": "315deg", "br": "135deg", "bl": "225deg"}.get(direction, "180deg")
                return {"background-image": f"linear-gradient({deg}, var(--tw-gradient-stops))"}
            if tok == "none":
                return {"background-image": "none"} if prefix == "bg" else None
            name, alpha = _split_alpha(tok)
            color = _color_value(name)
            if color is None:
                return None
            if alpha:
                color = _alpha(color, alpha)
            if prefix == "ring":
                return {"box-shadow": f"0 0 0 3px {color}"}
            return {prop: color}
        if cls.startswith(prefix + "-") and prefix == "text":
            return None

    if cls.startswith("from-") or cls.startswith("via-") or cls.startswith("to-"):
        kind = cls.split("-", 1)[0]
        color = _color_value(cls.split("-", 1)[1])
        if color:
            var = {"from": "--tw-gradient-from", "via": "--tw-gradient-via", "to": "--tw-gradient-to"}[kind]
            return {var: color}

    return None
