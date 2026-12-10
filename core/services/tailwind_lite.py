"""অফলাইন Tailwind সাবসেট — পাবলিক API।

বাংলা মন্তব্য
==============
লাইভ-প্রিভিউতে Tailwind-স্টাইল UI দেখাতে CDN দরকার হয় না: প্রজেক্টের সোর্স
স্ক্যান করে *ব্যবহৃত* utility-গুলো বের করা হয়, তারপর সেগুলোর CSS তৈরি হয়
(একই class-নাম, একই preflight)। অপ্রয়োজনীয় ক্লাস নেই — bundle ছোট থাকে।

ভাগ: :mod:`tailwind_tokens` (মান), :mod:`tailwind_constants` (preflight/
breakpoints), :mod:`tailwind_decls` (utility → declarations), আর এখানে
extract + compile। নতুন utility = ``tailwind_decls``-এ একটাই এন্ট্রি।
"""

from __future__ import annotations

import re
from typing import Iterable

from core.services.tailwind_constants import (
    _BREAKPOINTS,
    _KEYFRAMES,
    _PREFLIGHT,
    _VARIANT_RE,
)
from core.services.tailwind_decls import (  # noqa: F401 — public surface re-export
    _alpha,
    _cls,
    _color_value,
    _decls_for,
    _split_alpha,
    _variant_wrap,
)
from core.services.tailwind_tokens import _SPACING  # noqa: F401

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
