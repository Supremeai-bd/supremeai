"""visual_advisory — flat, stdlib-only code→image advisory for the isolated Brain image.

#2598 permanent-todo 1 (path ক): the isolated Docker image COPYs ``main.py`` flat
and has no ``core`` package, so this module carries a **parity-checked copy** of
``core.brain.visual_gen``-এর detection rule এবং zero-cost route payload। Brain
শুধু **advisory** দেয় (``advisory_only: true``) — dispatch/render সবসময়
platform side-এ (``apps/core/brain/visual_gen``), কোনো paid image API নয়
(issue #7)।

Parity contract: ``tests/test_tiny_brain_service.py`` এর
``test_visual_advisory_parity_with_director`` উভয় implementation-এর verdict
এক রাখে (EN + বাংলা fixture set)।
"""
from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------------------
# Parity copy of core/brain/visual_gen/director.py (EN + বাংলা keyword tables)।
# Director বদলালে parity test FAIL করবে — ইচ্ছাকৃত fail-closed drift signal.
# ---------------------------------------------------------------------------
VISUAL_NOUNS: tuple[str, ...] = (
    "image", "picture", "photo", "wallpaper", "banner", "poster", "logo",
    "thumbnail", "avatar", "gradient", "background", "orb", "ring", "chart",
    "diagram", "icon", "artwork", "illustration", "visual", "render",
    "ছবি", "ইমেজ", "পোস্টার", "ব্যানার", "লোগো", "গ্র্যাডিয়েন্ট", "পটভূমি",
    "ব্যাকগ্রাউন্ড", "নকশা", "চার্ট", "ডায়াগ্রাম", "ভিজ্যুয়াল", "ওয়ালপেপার",
)

CREATION_VERBS: tuple[str, ...] = (
    "create", "make", "generate", "draw", "design", "render", "build",
    "produce", "sketch", "visualize",
    "বানাও", "বানাওয়", "তৈরি", "করো", "আঁকা", "ডিজাইন", "জেনারেট", "বানাতে",
    "দেখাও", "লেখা",
)

STRONG_PHRASES: tuple[str, ...] = (
    "generate an image", "create an image", "make an image", "draw me",
    "design a banner", "design a poster", "wallpaper for", "background for",
    "ছবি বানাও", "ছবি তৈরি", "ইমেজ বানাও", "নকশা করো", "ডিজাইন করো",
    "ব্যানার বানাও", "পোস্টার তৈরি", "পটভূমি বানাও",
)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def is_visual_request(prompt: str) -> bool:
    """ইউজার requirement কি code-to-image lane-এর জন্য? (EN + বাংলা)"""
    text = _normalize(prompt)
    if not text:
        return False
    if any(phrase in text for phrase in STRONG_PHRASES):
        return True
    has_noun = any(word in text for word in VISUAL_NOUNS)
    has_verb = any(word in text for word in CREATION_VERBS)
    return has_noun and has_verb


def build_visual_advisory(prompt: str) -> dict[str, Any] | None:
    """Image intent থাকলে platform visual_gen payload-এর advisory copy, নাহলে None।"""
    if not is_visual_request(prompt):
        return None
    return {
        "routing_mode": "procedural_visual",
        "complexity": "simple",
        "execution": "core.brain.visual_gen.director.direct",
        "renderer": "core.brain.visual_gen.render.render_html",
        "provider": "procedural-visual",
        "model": "tiny-director-rules",
        "estimated_cost": 0.0,
        "prompt_length": len(prompt or ""),
        "reasoning": (
            "code-to-image lane: Tiny AI Brain emits a JSON SceneRecipe, "
            "rendered as SVG/HTML — no paid image API (issue #7)"
        ),
        "source": "visual_gen_advisory",
        "advisory_only": True,
        "dispatch": "caller → apps/core/brain/visual_gen (platform side)",
    }
