"""visual_gen — Zero-cost procedural / code-to-image generation (Tiny AI Brain).

যাচাই: 2026-12-20 · idea ledger ``Supremeai-bd/supremeai#7`` (Idea Batch:
Zero-Cost Procedural / Code-to-Image Generation via Tiny AI Brain), anchor
``core/brain/{cognitive_router,economic_optimizer,model_registry}.py``.

Doctrine (issue #7, row 1)
==========================
Paid image APIs (DALL-E / Imagen / Midjourney) এড়িয়ে আমাদের Tiny AI Brain
ইউজারের requirement পড়ে **JSON Scene Recipe** দেয় — সেটা হয় SVG/HTML কোডে
রেন্ডার হয় (live বা headless screenshot)। পিক্সেল আঁকা হয় না, কোড লেখা হয়।
ফলে resolution-independent, 100% free, এবং deterministic (seeded)।

সীমাবদ্ধতা (সৎভাবে): photorealistic human/animal/food photography এর জন্য
**নয়** — abstract 3D orbs, orbital rings, particle networks, aurora, mesh
gradients, UI backgrounds, banners, diagrams, charts এর জন্য তৈরি।

Public surface (stably importable; cognitive_router এখান থেকেই route নেয়)
    visual_gen_enabled()        -> bool   # SUPREMEAI_VISUAL_GEN flag (default on; =0 opt-out)
    is_visual_request(prompt)   -> bool   # EN + BN requirement detection
    build_visual_route(prompt)  -> dict   # cognitive_router routing payload
    direct(requirement)         -> SceneRecipe   # zero-cost rule-based director
    build_director_prompt(...)  -> str     # few-shot teaching prompt (tiny LLM)
    direct_with_llm(...)        -> SceneRecipe   # LLM path + rule fallback
    validate_recipe(dict)       -> SceneRecipe   # strict JSON contract
    render_svg / render_html / render_png        # code -> image backends
"""

from __future__ import annotations

import sys as _sys

from .director import (
    build_director_prompt,
    build_visual_route,
    direct,
    direct_with_llm,
    extract_json,
    is_visual_request,
    understood_by_rules,
    visual_gen_enabled,
)
from .primitives import PALETTES, PRIMITIVE_NAMES
from .render import (
    RasterBackendUnavailable,
    png_has_visible_pixels,
    render_html,
    render_png,
    render_svg,
)
from .scene_recipe import Canvas, Layer, RecipeError, SceneRecipe, validate_recipe
from .service import generate_code_to_image
from .svg_author import (
    build_svg_author_prompt,
    compose_svg_with_llm,
    default_llm_call,
    sanitize_authored_svg,
    svg_authoring_mode,
)

# Dual-namespace identity (repo convention, cf. core/brain/model_registry.py):
# ``brain.visual_gen`` এবং ``core.brain.visual_gen`` একই module object হবে।
_sys.modules.setdefault("brain.visual_gen", _sys.modules[__name__])
_sys.modules.setdefault("core.brain.visual_gen", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("brain") or _sys.modules.get("core.brain")
if _parent_pkg is not None:
    _sys.modules.setdefault("brain", _parent_pkg)
    _sys.modules.setdefault("core.brain", _parent_pkg)

__all__ = [
    "Canvas",
    "Layer",
    "PALETTES",
    "PRIMITIVE_NAMES",
    "RasterBackendUnavailable",
    "RecipeError",
    "SceneRecipe",
    "build_director_prompt",
    "build_svg_author_prompt",
    "compose_svg_with_llm",
    "default_llm_call",
    "build_visual_route",
    "direct",
    "direct_with_llm",
    "extract_json",
    "generate_code_to_image",
    "is_visual_request",
    "png_has_visible_pixels",
    "render_html",
    "render_png",
    "render_svg",
    "validate_recipe",
    "sanitize_authored_svg",
    "svg_authoring_mode",
    "understood_by_rules",
    "visual_gen_enabled",
]
