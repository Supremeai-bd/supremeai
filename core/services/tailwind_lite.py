"""Tailwind-lite — a tiny, offline-safe subset implementation of Tailwind utilities.

বাংলা মন্তব্য
==============
Live Preview-তে Tailwind CDN (``cdn.tailwindcss.com``) ব্যবহার করা হয় না কারণ:
  ১. সেটা প্রোডাকশনের জন্য নয় (JIT-in-browser, বড় payload);
  ২. নেটওয়ার্ক না থাকলে প্রিভিউ একেবারে নষ্ট;
  ৩. সেটা আমাদের নিজের CSP-র বাইরে তৃতীয়-পক্ষ স্ক্রিপ্ট।

তাই এখানে Tailwind-এর *সবচেয়ে বেশি ব্যবহৃত* ইউটিলিটি-শ্রেণির একটি ছোট,
ডিটারমিনিস্টিক ইমপ্লিমেন্টেশন রাখা হলো। কোনো নতুন ডিপেন্ডেন্সি নেই — শুধু
regex + dict। যেসব ক্লাস কভার করা যায় না সেগুলো নীরবে বাদ যায় (Tailwind-এর
মতোই অজানা ক্লাস = কিছুই হয় না) — ফলে ভাঙে না, শুধু কম স্টাইল হয়।
সম্পূর্ণ কভারেজ চাইলে প্রজেক্টে নিজের CSS লিখলেই হবে (index.css ইনলাইন হয়)।

Coverage: layout / flex / grid / spacing / sizing / typography / colors /
borders / radius / shadows / effects / transitions / transforms / position /
variants (hover:, focus:, active:, disabled:, md:, lg:, xl:, dark:)।
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# ── Tokens ───────────────────────────────────────────────────────────────
_SPACING: dict[str, str] = {
    "0": "0px",
    "px": "1px",
    "0.5": "0.125rem",
    "1": "0.25rem",
    "1.5": "0.375rem",
    "2": "0.5rem",
    "2.5": "0.625rem",
    "3": "0.75rem",
    "3.5": "0.875rem",
    "4": "1rem",
    "5": "1.25rem",
    "6": "1.5rem",
    "7": "1.75rem",
    "8": "2rem",
    "9": "2.25rem",
    "10": "2.5rem",
    "11": "2.75rem",
    "12": "3rem",
    "14": "3.5rem",
    "16": "4rem",
    "20": "5rem",
    "24": "6rem",
    "28": "7rem",
    "32": "8rem",
    "36": "9rem",
    "40": "10rem",
    "44": "11rem",
    "48": "12rem",
    "52": "13rem",
    "56": "14rem",
    "60": "15rem",
    "64": "16rem",
    "72": "18rem",
    "80": "20rem",
    "96": "24rem",
}

_COLORS: dict[str, str] = {
    "transparent": "transparent",
    "current": "currentColor",
    "inherit": "inherit",
    "white": "#ffffff",
    "black": "#000000",
    "slate-50": "#f8fafc", "slate-100": "#f1f5f9", "slate-200": "#e2e8f0", "slate-300": "#cbd5e1",
    "slate-400": "#94a3b8", "slate-500": "#64748b", "slate-600": "#475569", "slate-700": "#334155",
    "slate-800": "#1e293b", "slate-900": "#0f172a", "slate-950": "#020617",
    "gray-50": "#f9fafb", "gray-100": "#f3f4f6", "gray-200": "#e5e7eb", "gray-300": "#d1d5db",
    "gray-400": "#9ca3af", "gray-500": "#6b7280", "gray-600": "#4b5563", "gray-700": "#374151",
    "gray-800": "#1f2937", "gray-900": "#111827", "gray-950": "#030712",
    "zinc-50": "#fafafa", "zinc-100": "#f4f4f5", "zinc-200": "#e4e4e7", "zinc-300": "#d4d4d8",
    "zinc-400": "#a1a1aa", "zinc-500": "#71717a", "zinc-600": "#52525b", "zinc-700": "#3f3f46",
    "zinc-800": "#27272a", "zinc-900": "#18181b", "zinc-950": "#09090b",
    "neutral-100": "#f5f5f5", "neutral-200": "#e5e5e5", "neutral-400": "#a3a3a3",
    "neutral-500": "#737373", "neutral-700": "#404040", "neutral-800": "#262626", "neutral-900": "#171717",
    "red-50": "#fef2f2", "red-100": "#fee2e2", "red-200": "#fecaca", "red-300": "#fca5a5",
    "red-400": "#f87171", "red-500": "#ef4444", "red-600": "#dc2626", "red-700": "#b91c1c",
    "red-800": "#991b1b", "red-900": "#7f1d1d",
    "orange-50": "#fff7ed", "orange-100": "#ffedd5", "orange-300": "#fdba74", "orange-400": "#fb923c",
    "orange-500": "#f97316", "orange-600": "#ea580c", "orange-700": "#c2410c",
    "amber-50": "#fffbeb", "amber-100": "#fef3c7", "amber-200": "#fde68a", "amber-300": "#fcd34d",
    "amber-400": "#fbbf24", "amber-500": "#f59e0b", "amber-600": "#d97706", "amber-700": "#b45309",
    "yellow-300": "#fde047", "yellow-400": "#facc15", "yellow-500": "#eab308",
    "lime-400": "#a3e635", "lime-500": "#84cc16",
    "green-50": "#f0fdf4", "green-100": "#dcfce7", "green-200": "#bbf7d0", "green-300": "#86efac",
    "green-400": "#4ade80", "green-500": "#22c55e", "green-600": "#16a34a", "green-700": "#15803d",
    "emerald-50": "#ecfdf5", "emerald-100": "#d1fae5", "emerald-300": "#6ee7b7", "emerald-400": "#34d399",
    "emerald-500": "#10b981", "emerald-600": "#059669", "emerald-700": "#047857",
    "teal-400": "#2dd4bf", "teal-500": "#14b8a6", "teal-600": "#0d9488",
    "cyan-300": "#67e8f9", "cyan-400": "#22d3ee", "cyan-500": "#06b6d4", "cyan-600": "#0891b2",
    "sky-50": "#f0f9ff", "sky-100": "#e0f2fe", "sky-300": "#7dd3fc", "sky-400": "#38bdf8",
    "sky-500": "#0ea5e9", "sky-600": "#0284c7", "sky-700": "#0369a1",
    "blue-50": "#eff6ff", "blue-100": "#dbeafe", "blue-200": "#bfdbfe", "blue-300": "#93c5fd",
    "blue-400": "#60a5fa", "blue-500": "#3b82f6", "blue-600": "#2563eb", "blue-700": "#1d4ed8",
    "blue-800": "#1e40af", "blue-900": "#1e3a8a",
    "violet-100": "#ede9fe", "violet-200": "#ddd6fe", "violet-500": "#8b5cf6", "violet-600": "#7c3aed",
    "violet-700": "#6d28d9", "violet-900": "#4c1d95",
    "rose-50": "#fff1f2", "rose-100": "#ffe4e6", "rose-200": "#fecdd3", "rose-300": "#fda4af",
    "rose-500": "#f43f5e", "rose-600": "#e11d48", "rose-700": "#be123c",
    "indigo-50": "#eef2ff", "indigo-100": "#e0e7ff", "indigo-300": "#a5b4fc", "indigo-400": "#818cf8",
    "indigo-500": "#6366f1", "indigo-600": "#4f46e5", "indigo-700": "#4338ca", "indigo-900": "#312e81", "indigo-950": "#1e1b4b",
    "violet-300": "#c4b5fd", "violet-400": "#a78bfa", "violet-500": "#8b5cf6", "violet-600": "#7c3aed",
    "purple-400": "#c084fc", "purple-500": "#a855f7", "purple-600": "#9333ea", "purple-700": "#7e22ce",
    "fuchsia-400": "#e879f9", "fuchsia-500": "#d946ef", "fuchsia-600": "#c026d3",
    "pink-400": "#f472b6", "pink-500": "#ec4899", "pink-600": "#db2777",
    "rose-50": "#fff1f2", "rose-100": "#ffe4e6", "rose-300": "#fda4af", "rose-400": "#fb7185",
    "rose-500": "#f43f5e", "rose-600": "#e11d48",
}

_FONT_SIZES: dict[str, tuple[str, str]] = {
    "xs": ("0.75rem", "1rem"),
    "sm": ("0.875rem", "1.25rem"),
    "base": ("1rem", "1.5rem"),
    "lg": ("1.125rem", "1.75rem"),
    "xl": ("1.25rem", "1.75rem"),
    "2xl": ("1.5rem", "2rem"),
    "3xl": ("1.875rem", "2.25rem"),
    "4xl": ("2.25rem", "2.5rem"),
    "5xl": ("3rem", "1"),
    "6xl": ("3.75rem", "1"),
    "7xl": ("4.5rem", "1"),
    "8xl": ("6rem", "1"),
    "9xl": ("8rem", "1"),
}

_SHADOWS: dict[str, str] = {
    "sm": "0 1px 2px 0 rgb(0 0 0 / 0.05)",
    "": "0 1px 3px 0 rgb(0 0 0 / 0.1), 0 1px 2px -1px rgb(0 0 0 / 0.1)",
    "md": "0 4px 6px -1px rgb(0 0 0 / 0.1), 0 2px 4px -2px rgb(0 0 0 / 0.1)",
    "lg": "0 10px 15px -3px rgb(0 0 0 / 0.1), 0 4px 6px -4px rgb(0 0 0 / 0.1)",
    "xl": "0 20px 25px -5px rgb(0 0 0 / 0.1), 0 8px 10px -6px rgb(0 0 0 / 0.1)",
    "2xl": "0 25px 50px -12px rgb(0 0 0 / 0.25)",
    "none": "none",
}

_RADIUS: dict[str, str] = {
    "none": "0px",
    "sm": "0.125rem",
    "": "0.25rem",
    "md": "0.375rem",
    "lg": "0.5rem",
    "xl": "0.75rem",
    "2xl": "1rem",
    "3xl": "1.5rem",
    "full": "9999px",
}

_BREAKPOINTS = {"sm": "640px", "md": "768px", "lg": "1024px", "xl": "1280px", "2xl": "1536px"}

# Tailwind preflight-এর সংক্ষিপ্ত রূপ — প্রিভিউ যেন প্রজেক্টের লুকটাই দেখায়
_PREFLIGHT = """*,::before,::after{box-sizing:border-box;border-width:0;border-style:solid;border-color:#e5e7eb}
html{line-height:1.5;-webkit-text-size-adjust:100%;font-family:ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,"Noto Sans",sans-serif}
body{margin:0;line-height:inherit}
h1,h2,h3,h4,h5,h6{font-size:inherit;font-weight:inherit;margin:0}
p,blockquote,figure,hr,pre{margin:0}
a{color:inherit;text-decoration:inherit}
b,strong{font-weight:bolder}
code,kbd,samp,pre{font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;font-size:1em}
small{font-size:80%}
table{border-collapse:collapse;text-indent:0;border-color:inherit}
button,input,optgroup,select,textarea{font-family:inherit;font-size:100%;font-weight:inherit;line-height:inherit;color:inherit;margin:0;padding:0}
button,[type=button],[type=reset],[type=submit]{-webkit-appearance:button;background-color:transparent;background-image:none;cursor:pointer}
textarea{resize:vertical}
input::placeholder,textarea::placeholder{opacity:1;color:#9ca3af}
img,svg,video,canvas,audio,iframe,embed,object{display:block;vertical-align:middle}
img,video{max-width:100%;height:auto}
ol,ul,menu{list-style:none;margin:0;padding:0}
[type=checkbox],[type=radio]{-webkit-appearance:none;appearance:none;padding:0;display:inline-block;vertical-align:middle;background-origin:border-box}
:disabled{cursor:not-allowed}
"""

_KEYFRAMES = """
@keyframes tw-spin{to{transform:rotate(360deg)}}
@keyframes tw-pulse{50%{opacity:.5}}
@keyframes tw-bounce{0%,100%{transform:translateY(-25%);animation-timing-function:cubic-bezier(.8,0,1,1)}50%{transform:none;animation-timing-function:cubic-bezier(0,0,.2,1)}}
@keyframes tw-ping{75%,100%{transform:scale(2);opacity:0}}
"""


_VARIANT_RE = re.compile(r"^(?:(sm|md|lg|xl|2xl|dark|hover|focus|focus-within|focus-visible|active|disabled|group-hover|first|last|odd|even|placeholder):)+(.+)$")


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


_BORDER_STYLES: dict[str, str] = {
    "border-solid": "solid",
    "border-dashed": "dashed",
    "border-dotted": "dotted",
    "border-double": "double",
    "border-none": "none",
}


_ANIMATIONS: dict[str, str] = {
    "animate-none": "none",
    "animate-spin": "tw-spin 1s linear infinite",
    "animate-pulse": "tw-pulse 2s cubic-bezier(.4,0,.6,1) infinite",
    "animate-bounce": "tw-bounce 1s infinite",
    "animate-ping": "tw-ping 1s cubic-bezier(0,0,.2,1) infinite",
    "animate-ping-slow": "tw-ping 2s cubic-bezier(0,0,.2,1) infinite",
}


def _decls_for(cls: str) -> dict[str, str] | None:
    """একটি বেস-ইউটিলিটি → declarations (variant ছাড়া)।"""
    # ── display / layout
    simple = {
        "block": {"display": "block"}, "inline-block": {"display": "inline-block"},
        "inline": {"display": "inline"}, "flex": {"display": "flex"},
        "inline-flex": {"display": "inline-flex"}, "grid": {"display": "grid"},
        "inline-grid": {"display": "inline-grid"}, "hidden": {"display": "none"},
        "contents": {"display": "contents"}, "flow-root": {"display": "flow-root"},
        "relative": {"position": "relative"}, "absolute": {"position": "absolute"},
        "fixed": {"position": "fixed"}, "sticky": {"position": "sticky"},
        "static": {"position": "static"},
        "flex-row": {"flex-direction": "row"}, "flex-row-reverse": {"flex-direction": "row-reverse"},
        "flex-col": {"flex-direction": "column"}, "flex-col-reverse": {"flex-direction": "column-reverse"},
        "flex-wrap": {"flex-wrap": "wrap"}, "flex-nowrap": {"flex-wrap": "nowrap"},
        "flex-wrap-reverse": {"flex-wrap": "wrap-reverse"},
        "flex-1": {"flex": "1 1 0%"}, "flex-auto": {"flex": "1 1 auto"},
        "flex-initial": {"flex": "0 1 auto"}, "flex-none": {"flex": "none"},
        "grow": {"flex-grow": "1"}, "grow-0": {"flex-grow": "0"},
        "shrink": {"flex-shrink": "1"}, "shrink-0": {"flex-shrink": "0"},
        "items-start": {"align-items": "flex-start"}, "items-center": {"align-items": "center"},
        "items-end": {"align-items": "flex-end"}, "items-baseline": {"align-items": "baseline"},
        "items-stretch": {"align-items": "stretch"},
        "justify-normal": {"justify-content": "normal"}, "justify-start": {"justify-content": "flex-start"},
        "justify-center": {"justify-content": "center"}, "justify-end": {"justify-content": "flex-end"},
        "justify-between": {"justify-content": "space-between"},
        "justify-around": {"justify-content": "space-around"},
        "justify-evenly": {"justify-content": "space-evenly"},
        "self-auto": {"align-self": "auto"}, "self-start": {"align-self": "flex-start"},
        "self-center": {"align-self": "center"}, "self-end": {"align-self": "flex-end"},
        "self-stretch": {"align-self": "stretch"},
        "text-left": {"text-align": "left"}, "text-center": {"text-align": "center"},
        "text-right": {"text-align": "right"}, "text-justify": {"text-align": "justify"},
        "italic": {"font-style": "italic"}, "not-italic": {"font-style": "normal"},
        "uppercase": {"text-transform": "uppercase"}, "lowercase": {"text-transform": "lowercase"},
        "capitalize": {"text-transform": "capitalize"}, "normal-case": {"text-transform": "none"},
        "underline": {"text-decoration-line": "underline"},
        "line-through": {"text-decoration-line": "line-through"},
        "no-underline": {"text-decoration-line": "none"},
        "truncate": {"overflow": "hidden", "text-overflow": "ellipsis", "white-space": "nowrap"},
        "overflow-hidden": {"overflow": "hidden"}, "overflow-auto": {"overflow": "auto"},
        "overflow-scroll": {"overflow": "scroll"}, "overflow-visible": {"overflow": "visible"},
        "overflow-x-auto": {"overflow-x": "auto"}, "overflow-y-auto": {"overflow-y": "auto"},
        "overflow-x-hidden": {"overflow-x": "hidden"}, "overflow-y-hidden": {"overflow-y": "hidden"},
        "whitespace-nowrap": {"white-space": "nowrap"}, "whitespace-normal": {"white-space": "normal"},
        "whitespace-pre": {"white-space": "pre"}, "whitespace-pre-wrap": {"white-space": "pre-wrap"},
        "break-words": {"overflow-wrap": "break-word"},
        "cursor-pointer": {"cursor": "pointer"}, "cursor-default": {"cursor": "default"},
        "cursor-not-allowed": {"cursor": "not-allowed"}, "cursor-text": {"cursor": "text"},
        "select-none": {"user-select": "none"}, "select-text": {"user-select": "text"},
        "select-all": {"user-select": "all"},
        "pointer-events-none": {"pointer-events": "none"},
        "pointer-events-auto": {"pointer-events": "auto"},
        "opacity-0": {"opacity": "0"}, "opacity-5": {"opacity": "0.05"},
        "opacity-10": {"opacity": "0.1"}, "opacity-20": {"opacity": "0.2"},
        "opacity-25": {"opacity": "0.25"}, "opacity-30": {"opacity": "0.3"},
        "opacity-40": {"opacity": "0.4"}, "opacity-50": {"opacity": "0.5"},
        "opacity-60": {"opacity": "0.6"}, "opacity-70": {"opacity": "0.7"},
        "opacity-75": {"opacity": "0.75"}, "opacity-80": {"opacity": "0.8"},
        "opacity-90": {"opacity": "0.9"}, "opacity-95": {"opacity": "0.95"},
        "opacity-100": {"opacity": "1"},
        "rounded-none": {"border-radius": _RADIUS["none"]},
        "rounded": {"border-radius": _RADIUS[""]},
        "rounded-sm": {"border-radius": _RADIUS["sm"]},
        "rounded-md": {"border-radius": _RADIUS["md"]},
        "rounded-lg": {"border-radius": _RADIUS["lg"]},
        "rounded-xl": {"border-radius": _RADIUS["xl"]},
        "rounded-2xl": {"border-radius": _RADIUS["2xl"]},
        "rounded-3xl": {"border-radius": _RADIUS["3xl"]},
        "rounded-full": {"border-radius": _RADIUS["full"]},
        "rounded-t-lg": {"border-top-left-radius": _RADIUS["lg"], "border-top-right-radius": _RADIUS["lg"]},
        "rounded-b-lg": {"border-bottom-left-radius": _RADIUS["lg"], "border-bottom-right-radius": _RADIUS["lg"]},
        "border": {"border-width": "1px"}, "border-0": {"border-width": "0px"},
        "border-2": {"border-width": "2px"}, "border-4": {"border-width": "4px"},
        "border-t": {"border-top-width": "1px"}, "border-b": {"border-bottom-width": "1px"},
        "border-l": {"border-left-width": "1px"}, "border-r": {"border-right-width": "1px"},
        "shadow-sm": {"box-shadow": _SHADOWS["sm"]},
        "shadow": {"box-shadow": _SHADOWS[""]},
        "shadow-md": {"box-shadow": _SHADOWS["md"]},
        "shadow-lg": {"box-shadow": _SHADOWS["lg"]},
        "shadow-xl": {"box-shadow": _SHADOWS["xl"]},
        "shadow-2xl": {"box-shadow": _SHADOWS["2xl"]},
        "shadow-none": {"box-shadow": "none"},
        "transition": {"transition-property": "color,background-color,border-color,text-decoration-color,fill,stroke,opacity,box-shadow,transform,filter,backdrop-filter", "transition-timing-function": "cubic-bezier(0.4,0,0.2,1)", "transition-duration": "150ms"},
        "transition-all": {"transition-property": "all", "transition-timing-function": "cubic-bezier(0.4,0,0.2,1)", "transition-duration": "150ms"},
        "transition-colors": {"transition-property": "color,background-color,border-color,fill,stroke", "transition-timing-function": "cubic-bezier(0.4,0,0.2,1)", "transition-duration": "150ms"},
        "transition-none": {"transition-property": "none"},
        "duration-75": {"transition-duration": "75ms"}, "duration-100": {"transition-duration": "100ms"},
        "duration-150": {"transition-duration": "150ms"}, "duration-200": {"transition-duration": "200ms"},
        "duration-300": {"transition-duration": "300ms"}, "duration-500": {"transition-duration": "500ms"},
        "duration-700": {"transition-duration": "700ms"},
        "ease-in": {"transition-timing-function": "cubic-bezier(0.4,0,1,1)"},
        "ease-out": {"transition-timing-function": "cubic-bezier(0,0,0.2,1)"},
        "ease-in-out": {"transition-timing-function": "cubic-bezier(0.4,0,0.2,1)"},
        "ease-linear": {"transition-timing-function": "linear"},
        "antialiased": {"-webkit-font-smoothing": "antialiased", "-moz-osx-font-smoothing": "grayscale"},
        "outline-none": {"outline": "2px solid transparent", "outline-offset": "2px"},
        "ring-0": {"box-shadow": "0 0 #0000"},
        "ring-1": {"--tw-ring-shadow": "0 0 0 1px", "box-shadow": "0 0 0 1px"},
        "ring-2": {"box-shadow": "0 0 0 2px"},
        "ring": {"box-shadow": "0 0 0 3px"},
        "sr-only": {"position": "absolute", "width": "1px", "height": "1px", "padding": "0", "margin": "-1px", "overflow": "hidden", "clip": "rect(0,0,0,0)", "white-space": "nowrap", "border-width": "0"},
        "aspect-auto": {"aspect-ratio": "auto"},
        "aspect-square": {"aspect-ratio": "1 / 1"},
        "aspect-video": {"aspect-ratio": "16 / 9"},
        "inset-0": {"inset": "0px"},
        "isolate": {"isolation": "isolate"},
        "object-cover": {"object-fit": "cover"}, "object-contain": {"object-fit": "contain"},
        "object-center": {"object-position": "center"},
        "backdrop-blur": {"backdrop-filter": "blur(8px)"},
        "backdrop-blur-sm": {"backdrop-filter": "blur(4px)"},
        "backdrop-blur-md": {"backdrop-filter": "blur(12px)"},
        "backdrop-blur-lg": {"backdrop-filter": "blur(16px)"},
        "blur": {"filter": "blur(8px)"}, "blur-none": {"filter": "none"},
        "grayscale": {"filter": "grayscale(100%)"},
        "font-sans": {"font-family": 'ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif'},
        "font-serif": {"font-family": 'ui-serif,Georgia,Cambria,"Times New Roman",serif'},
        "font-mono": {"font-family": 'ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace'},
        "font-thin": {"font-weight": "100"}, "font-light": {"font-weight": "300"},
        "font-normal": {"font-weight": "400"}, "font-medium": {"font-weight": "500"},
        "font-semibold": {"font-weight": "600"}, "font-bold": {"font-weight": "700"},
        "font-extrabold": {"font-weight": "800"}, "font-black": {"font-weight": "900"},
        "tracking-tighter": {"letter-spacing": "-0.05em"}, "tracking-tight": {"letter-spacing": "-0.025em"},
        "tracking-normal": {"letter-spacing": "0em"}, "tracking-wide": {"letter-spacing": "0.025em"},
        "tracking-wider": {"letter-spacing": "0.05em"}, "tracking-widest": {"letter-spacing": "0.1em"},
        "leading-none": {"line-height": "1"}, "leading-tight": {"line-height": "1.25"},
        "leading-snug": {"line-height": "1.375"}, "leading-normal": {"line-height": "1.5"},
        "leading-relaxed": {"line-height": "1.625"}, "leading-loose": {"line-height": "2"},
        "w-full": {"width": "100%"}, "w-screen": {"width": "100vw"}, "w-auto": {"width": "auto"},
        "h-full": {"height": "100%"}, "h-screen": {"height": "100vh"}, "h-auto": {"height": "auto"},
        "min-w-full": {"min-width": "100%"},
        "min-h-screen": {"min-height": "100vh"}, "min-h-full": {"min-height": "100%"},
        "max-w-xs": {"max-width": "20rem"}, "max-w-sm": {"max-width": "24rem"},
        "max-w-md": {"max-width": "28rem"}, "max-w-lg": {"max-width": "32rem"},
        "max-w-xl": {"max-width": "36rem"}, "max-w-2xl": {"max-width": "42rem"},
        "max-w-3xl": {"max-width": "48rem"}, "max-w-4xl": {"max-width": "56rem"},
        "max-w-5xl": {"max-width": "64rem"}, "max-w-6xl": {"max-width": "72rem"},
        "max-w-full": {"max-width": "100%"}, "max-w-none": {"max-width": "none"},
        "mx-auto": {"margin-left": "auto", "margin-right": "auto"},
        "space-y-0": {},  # handled by spacing loop below
    }
    if cls in simple and simple[cls]:
        return dict(simple[cls])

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


_CLASS_ATTR_RE = re.compile(
    r"""(?:class|className|classList\.(?:add|remove|toggle|replace))?\s*=?\s*["'`]([^"'`]+)["'`]"""
)


def extract_used_utilities(source: str) -> list[str]:
    """কোড-টেক্সট থেকে class-নামের টোকেন বের করা (leading `-`, variant-সহ)।"""
    tokens: set[str] = set()
    for m in _CLASS_ATTR_RE.finditer(source):
        chunk = m.group(1)
        if not chunk or len(chunk) > 2000:
            continue
        for raw in re.split(r"\s+", chunk):
            tok = raw.strip()
            if not tok or len(tok) > 120:
                continue
            if re.match(r"^[a-z0-9:[\]/.\-!%#(),_+*&>~=\s]+$", tok) and re.search(r"[a-z]", tok):
                tokens.add(tok)
    # plain string literals / template-literal-এ থাকা টোকেনগুলোও ধরার চেষ্টা
    for m in re.finditer(r"[\"'`]([a-z0-9:\[\]/.\-][a-z0-9:\[\]/.\- ]{2,200})[\"'`]", source):
        for raw in m.group(1).split():
            if _looks_like_utility(raw):
                tokens.add(raw)
    return sorted(tokens)


def _looks_like_utility(tok: str) -> bool:
    if tok in ("true", "false", "null", "undefined"):
        return False
    body = tok.split(":")[-1].lstrip("-!")
    if not body or not re.match(r"^[a-z]", body):
        return False
    return bool(_decls_for(body) or _variant_only(body))


def _variant_only(body: str) -> dict[str, str] | None:
    """Variant-prefixed হলেও বেস-ইউটিলিটি চেনা যায় কিনা (extract-time ফিল্টার)।"""
    return None


def utilities_to_css(tokens: Iterable[str]) -> str:
    """টোকেন-সেট → CSS টেক্সট (deterministic order, deduped)।"""
    rules: list[str] = []
    seen: set[str] = set()
    deep: list[str] = []
    for token in tokens:
        if token in seen:
            continue
        seen.add(token)
        important = token.endswith("!")
        core = token.rstrip("!")
        neg = core.startswith("-")
        if neg:
            core = core[1:]
        parts = core.split(":")
        variants, base = parts[:-1], parts[-1]
        decls = _decls_for(base)
        if not decls:
            continue
        if neg:
            decls = {
                k: (v[1:] if v.startswith("-") else f"-{v}")
                for k, v in decls.items()
                if not k.startswith("__")
            }
        # variant wrapper
        wrapped = _variant_wrap(token.rstrip("!"), variants)
        if not wrapped:
            continue
        selector, media = wrapped  # type: ignore[misc]
        body = "".join(f"{k}:{v}{'!important' if important else ''};" for k, v in decls.items() if not k.startswith("__"))
        if not body:
            continue
        rule = f"{selector}{{{body}}}"
        if media:
            rule = f"@media {media}{{{rule}}}"
        (deep if media else rules).append(rule)
        # child-relation helper (space-x/y)
        if decls.get("__child_selector"):
            child = f"{selector} {decls['__child_selector']}{{{decls.get('__child_margin','')}}}"
            rules.append(child)
    return _PREFLIGHT + _KEYFRAMES + "\n" + "\n".join(rules + deep)


def coverage_report(tokens: Iterable[str]) -> dict[str, int]:
    """কতগুলো ক্লাস সত্যিই কভার হলো — honest reporting-এর জন্য।"""
    total = covered = 0
    for token in set(tokens):
        core = token.rstrip("!").split(":")[-1].lstrip("-")
        total += 1
        if _decls_for(core):
            covered += 1
    return {"total": total, "covered": covered, "missing": total - covered}


__all__ = ["extract_used_utilities", "utilities_to_css", "coverage_report"]
