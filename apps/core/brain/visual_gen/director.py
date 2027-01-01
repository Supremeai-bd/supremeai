"""Tiny AI Director — ইউজারের requirement → JSON SceneRecipe (issue #7 ধাপ ২)।

তিনটা পথ, তিনটাই zero-cost:

1. **Rule director** (``direct``): deterministic keyword scoring (EN + বাংলা)।
   কোনো model ছাড়াই কাজ করে — এটাই offline fallback ও baseline।
2. **Tiny-model director** (``build_director_prompt`` + ``direct_with_llm``):
   1B–7B / LoRA মডেলকে শেখানো হয় এই few-shot prompt দিয়ে — output শুধু
   JSON recipe, অন্য কিছু নয়। Invalid output হলে rule director-এ নেমে আসে।
3. **Router glue** (``build_visual_route``): ``cognitive_router`` flag-enabled
   হলে এই payload ফেরায় — paid image API ছাড়াই procedural-visual lane।

শুধু stdlib — কোনো বাইরের dependency নেই (bridge doctrine)।
"""

from __future__ import annotations

import json
import os
import re
import zlib
from collections.abc import Callable
from typing import Any

from .primitives import BACKGROUND_PRIMITIVES, PRIMITIVE_NAMES, resolve_palette
from .scene_recipe import SCHEMA_VERSION, SceneRecipe, validate_recipe

# ---------------------------------------------------------------------------
# Requirement detection (EN + বাংলা)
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

# ---------------------------------------------------------------------------
# Primitive keyword tables (EN + বাংলা) — rule director-এর "শেখার" মূল অংশ
# ---------------------------------------------------------------------------
PRIMITIVE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "crystalline_orb": (
        "orb", "crystal", "sphere", "bubble", "gem", "planet", "ball",
        "গোলক", "মুক্তা", "হীরা", "বুদবুদ", "গ্রহ",
    ),
    "orbital_rings": (
        "ring", "orbit", "orbital", "saturn", "ellipse",
        "কক্ষপথ", "রিং", "চাঁদের কক্ষ",
    ),
    "particle_constellation": (
        "particle", "network", "constellation", "starfield", "stars", "dots",
        "nodes", "galaxy",
        "তারা", "নক্ষত্র", "কণা", "জাল", "নেটওয়ার্ক",
    ),
    "aurora_band": (
        "aurora", "northern light", "ribbons", "nightsky",
        "অরোরা", "উত্তরোজ্জ্বল",
    ),
    "mesh_gradient": (
        "mesh", "gradient", "soft background", "blurred color", "colorful backdrop",
        "গ্র্যাডিয়েন্ট", "মেশ", "রঙিন ব্যাকগ্রাউন্ড",
    ),
    "glass_banner": (
        "banner", "card", "glassmorphism", "frosted", "label plate", "hero text",
        "ব্যানার", "কার্ড", "কাচের মতো", "লেবেল",
    ),
    "wave_field": (
        "wave", "waves", "ocean", "sea", "sine", "sound", "ripple",
        "তরঙ্গ", "সমুদ্র", "ঢেউ",
    ),
    "grid_flux": (
        "grid", "tech", "circuit", "cyber", "matrix", "dashboard bg",
        "গ্রিড", "প্রযুক্তি", "সার্কিট",
    ),
    "contour_lines": (
        "contour", "topographic", "topology", "map lines", "elevation",
        "কন্টুর", "ভূমি", "মানচিত্র",
    ),
    "noise_cloud": (
        "cloud", "clouds", "fog", "mist", "smoke", "noise", "texture", "nebula",
        "মেঘ", "কুয়াশা", "ধোঁয়া", "নয়েজ",
    ),
    "data_bars": (
        "chart", "bar chart", "graph", "statistics", "analytics", "metrics",
        "চার্ট", "গ্রাফ", "পরিসংখ্যান", "বার",
    ),
    "flow_diagram": (
        "diagram", "flow", "flowchart", "pipeline", "architecture", "nodes and edges",
        "ডায়াগ্রাম", "ফ্লো", "পাইপলাইন", "কাঠামো",
    ),
    "sunburst": (
        "sunburst", "sun", "rays", "burst", "explosion", "radial", "emblem",
        "সূর্য", "রশ্মি", "বিস্ফোরণ", "জ্যোৎস্না",
    ),
    # বাংলা (#3277): scene primitive — "sunset"-এ "sun" substring-এ sunburst-ও score পায়,
    # তাই _SCENE_SUPPRESSES দৃশ্যটিকে জেতায় (user দৃশ্য চেয়েছে, emblem নয়)।
    "sunset_scene": (
        "sunset", "sunrise", "dusk", "golden hour", "setting sun",
        "সূর্যাস্ত", "সূর্য্যাস্ত", "সূর্যোদয়", "গোধূলি",
    ),
    "hex_field": (
        "hex", "hexagon", "honeycomb", "honeycomb pattern",
        "ষড়ভুজ", "মৌমাখির ছালা",
    ),
    "flower_bloom": (
        "flower", "sunflower", "rose", "tulip", "daisy", "blossom", "bloom",
        "lotus", "orchid", "petals",
        "ফুল", "সূর্যমুখী", "গোলাপ", "টিউলিপ", "শাপলা", "পদ্ম", "অর্কিড",
    ),
}

# mood keyword → palette
PALETTE_MOODS: dict[str, tuple[str, ...]] = {
    "sovereign": (
        "green", "emerald", "mint", "brand", "supreme",
        "সবুজ", "এমারাল্ড", "ব্র্যান্ড",
    ),
    "garden": (
        "flower", "garden", "bloom", "spring", "sunflower", "rose",
        "ফুল", "বাগান", "সূর্যমুখী", "গোলাপ",
    ),
    "aurora": (
        "aurora", "teal", "purple", "violet", "colorful", "rainbow", "multi color",
        "অরোরা", "বেগুনি", "রঙ্গীন", "নীল-সবুজ",
    ),
    "sunset": (
        "warm", "orange", "sunset", "sunrise", "dawn", "dusk", "fire", "red", "gold",
        "yellow", "amber",
        "উষ্ণ", "কমলা", "সূর্যাস্ত", "সূর্যোদয়", "ভোর", "গোধূলি", "লাল", "হলুদ", "সোনালি",
    ),
    "ocean": (
        "blue", "ocean", "sea", "sky", "cyan", "cool", "water",
        "নীল", "সমুদ্র", "আকাশ", "জল",
    ),
    "violet": (
        "violet", "purple", "lavender", "mystic", "galaxy purple",
        "বেগুনি", "ল্যাভেন্ডার",
    ),
    "mono": (
        "monochrome", "black and white", "grayscale", "minimal", "dark", "noir",
        "একরঙা", "কালো-সাদা", "মনোক্রোম",
    ),
}

_CANVAS_KEYWORDS: dict[str, tuple[int, int, tuple[str, ...]]] = {
    # keyword → (w, h, extra phrases)
    "square": (1080, 1080, ("square", "স্কয়ার", "১:১")),
    "portrait": (1080, 1920, ("portrait", "vertical", "story", "রিলস", "স্টোরি")),
    "wide": (1920, 1080, ("wide", "wallpaper", "desktop", "ওয়ালপেপার", "ডেস্কটপ")),
    "banner": (1920, 640, ("banner size", "গ্রাফিক ব্যানার")),
    "4k": (3840, 2160, ("4k", "৪কে")),
}


def visual_gen_enabled() -> bool:
    """Feature flag: ``SUPREMEAI_VISUAL_GEN`` — default **on** (free-first owner
    policy 2026-12-21)। Opt-out/rollback: ``SUPREMEAI_VISUAL_GEN=0``।"""
    return os.getenv("SUPREMEAI_VISUAL_GEN", "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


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


def score_primitives(text: str) -> list[tuple[str, int]]:
    """keyword-hit score অনুযায়ী primitives (বেশি আগে)।"""
    scores: list[tuple[str, int]] = []
    for name in PRIMITIVE_NAMES:
        hits = sum(1 for kw in PRIMITIVE_KEYWORDS.get(name, ()) if kw in text)
        if hits:
            scores.append((name, hits))
    scores.sort(key=lambda item: (-item[1], PRIMITIVE_NAMES.index(item[0])))
    return scores


def understood_by_rules(user_requirement: str) -> bool:
    """rule director কি অনুরোধটি "বুঝেছে" — অর্থাৎ catalog-এর কোনো primitive-এর keyword মিলেছে?

    বাংলা (#3280): keyword-hit না থাকলে ``direct`` default composition দেয় — সেটি "বোঝা যায়নি"
    অনুরোধ, যেখানে model-লেখা SVG lane (``svg_author``) চেষ্টা করার যোগ্য।
    """
    return bool(score_primitives(_normalize(user_requirement)))


def choose_palette(text: str) -> str:
    for palette_name, keywords in PALETTE_MOODS.items():
        if any(kw in text for kw in keywords):
            return palette_name
    return "sovereign"  # brand default


def choose_canvas(text: str) -> tuple[int, int]:
    for _key, (w, h, phrases) in _CANVAS_KEYWORDS.items():
        if any(phrase in text for phrase in phrases):
            return w, h
    return 1280, 720


def _seed_for(text: str) -> int:
    """Deterministic seed — Python hash() salted, তাই CRC32।"""
    return zlib.crc32(text.encode("utf-8")) & 0x7FFFFFFF


#: scene primitive → যে abstract counterpart-কে সে প্রতিস্থাপন করে (#3277)।
#: "sunset"-এ "sun" substring-এ sunburst-ও score পায়; user দৃশ্য চেয়েছে (আকাশ-দিগন্ত-পানি),
#: emblem নয় — তাই scene থাকলে counterpart বাদ যায় এবং scene প্রথম layer হয়।
_SCENE_SUPPRESSES: dict[str, str] = {"sunset_scene": "sunburst"}


def direct(user_requirement: str) -> SceneRecipe:
    """Rule-based zero-cost director: requirement → validated SceneRecipe।"""
    text = _normalize(user_requirement)
    scored = score_primitives(text)
    scene_hits = {name for name, _ in scored if name in _SCENE_SUPPRESSES}
    if scene_hits:
        suppressed = {_SCENE_SUPPRESSES[name] for name in scene_hits}
        scored = [item for item in scored if item[0] not in suppressed]
        # বাংলা: stable sort — scene সবার আগে, বাকি score-order অক্ষত।
        scored.sort(key=lambda item: item[0] not in scene_hits)

    chosen: list[str] = []
    if scored:
        chosen.append(scored[0][0])
        # দ্বিতীয় সুযোগ: background + foreground মিলে একটা composed scene
        if len(scored) > 1 and scored[1][1] >= 1:
            second = scored[1][0]
            if second not in chosen:
                chosen.append(second)
    if not chosen:
        chosen = ["mesh_gradient", "crystalline_orb"]  # sensible default composition

    # ফুলের ছবিতে নরম ব্যাকগ্রাউন্ড জুড়ে দাও (bloom একা ভাসবে না)।
    if "flower_bloom" in chosen and not any(
        n in BACKGROUND_PRIMITIVES for n in chosen
    ):
        chosen.insert(0, "mesh_gradient")

    # background class আগে (painter's order)
    chosen.sort(key=lambda n: 0 if n in BACKGROUND_PRIMITIVES else 1)

    # bloom সবার ওপরে (foreground) — sunburst-এর সাথেও টাই হলে ফুলই জিতবে।
    if "flower_bloom" in chosen:
        chosen.remove("flower_bloom")
        chosen.append("flower_bloom")

    palette_name = choose_palette(text)
    width, height = choose_canvas(text)
    palette = resolve_palette(palette_name)

    layers: list[dict[str, Any]] = [
        {"primitive": name, "params": {}, "opacity": 1.0} for name in chosen
    ]
    # glass_banner-এ ইউজারের কথা থেকে label বাছাই (সংক্ষিপ্ত)
    for layer in layers:
        if layer["primitive"] == "glass_banner":
            layer["params"] = {"label": _banner_label(user_requirement)}

    recipe = validate_recipe(
        {
            "version": SCHEMA_VERSION,
            "canvas": {"width": width, "height": height, "background": _background_for(
                palette_name, text
            )},
            "palette": list(palette),
            "layers": layers,
            "seed": _seed_for(user_requirement),
            "title": (user_requirement or "untitled")[:80],
        }
    )
    return recipe


def _background_for(palette_name: str, text: str) -> str:
    """Canvas background — palette-র গাঢ় রঙ, "light" মুড হলে হালকা।"""
    if any(kw in text for kw in ("light", "white", "সাদা", "হালকা")):
        return "#F4F7F5"
    dark = {
        "sovereign": "#0A100E",
        "aurora": "#0A0F1A",
        "sunset": "#150D08",
        "ocean": "#08111F",
        "violet": "#100B1C",
        "mono": "#0C0E0D",
        "garden": "#0E1408",
    }
    return dark.get(palette_name, "#0A100E")


def _banner_label(requirement: str) -> str:
    words = re.findall(r"[\wÀ-ÿ]+", requirement or "")
    if not words:
        return "SupremeAI"
    label = " ".join(words[:4])
    return label[:40]


# ---------------------------------------------------------------------------
# Tiny-model teaching prompt (few-shot) + LLM adapter
# ---------------------------------------------------------------------------
_DIRECTOR_SYSTEM = """\
You are the Tiny AI Director of SupremeAI — you convert a user's image or
visual requirement into a JSON Scene Recipe. You NEVER write pixel code,
HTML, CSS, SVG, or JavaScript yourself, and you NEVER call a paid image API.
You only choose primitives and parameters from the fixed catalog.

Catalog of primitives (pick 1-3, background-type first):
  crystalline_orb, orbital_rings, particle_constellation, aurora_band,
  mesh_gradient, glass_banner, wave_field, grid_flux, contour_lines,
  noise_cloud, data_bars, flow_diagram, sunset_scene, sunburst, hex_field,
  flower_bloom
  sunset_scene = a code-drawn sunset/sunrise landscape (sky gradient, sun at
  the horizon, hills, water reflection, clouds, birds) — a SCENE, not an emblem.

Palette names: sovereign | aurora | sunset | ocean | violet | mono | garden
Canvas: width/height integers 64..4096 (default 1280x720; 1080x1080 square,
1080x1920 story/portrait, 1920x1080 wide/wallpaper).
Layers use painter's order: background primitives first, foreground last.

Hard rules:
1. Output ONE JSON object only — no prose, no code fences, no explanation.
2. Keys exactly: version, canvas, palette, layers, seed, title.
   version is always 1. palette may be a name or 1-8 "#RRGGBB" colors.
   Each layer: {"primitive", "params", "opacity"}; params use catalog defaults
   when omitted; unknown keys are rejected by the validator.
3. NEVER request photorealistic humans, animals, food, or real photos.
   Map such requests to abstract geometry (orbs, gradients, particles) —
   EXCEPT flowers and plants: draw those with the stylized flower_bloom
   illustration primitive (code-drawn petals/stem, never a photo).
4. seed is a non-negative integer — reuse the same seed for reproducibility.
5. Keep title <= 80 chars, label <= 40 chars.
6. A sunset / sunrise / dusk request ("sunset", "সূর্যাস্ত", "সূর্যোদয়") is a
   LANDSCAPE: use sunset_scene as the first layer — never sunburst (that is
   an abstract ray emblem). Pick palette "sunset" for it.

Example 3 (বাংলা — scene):
Requirement: "একটি সুন্দর সূর্যাস্তের ছবি তৈরি করো"
Output: {"version":1,"canvas":{"width":1280,"height":720,"background":"#150D08"},"palette":"sunset","layers":[{"primitive":"sunset_scene","params":{"water":true,"hills":true},"opacity":1}],"seed":3307,"title":"সূর্যাস্তের দৃশ্য"}

Example 1 (English):
Requirement: "A calm ocean-blue hero background with soft waves for my landing page"
Output: {"version":1,"canvas":{"width":1920,"height":1080,"background":"#08111F"},"palette":"ocean","layers":[{"primitive":"mesh_gradient","params":{"blobs":4},"opacity":0.9},{"primitive":"wave_field","params":{"waves":6},"opacity":0.8},{"primitive":"glass_banner","params":{"label":"Ocean Hero","sublabel":"landing page"},"opacity":1}],"seed":4242,"title":"Ocean hero background"}

Example 2 (বাংলা):
Requirement: "সবুজ রঙের একটা জ্বলন্ত গোলক আর তার চারপাশে কক্ষপথের রিং দিয়ে পোস্টার বানাও"
Output: {"version":1,"canvas":{"width":1080,"height":1350,"background":"#0A100E"},"palette":"sovereign","layers":[{"primitive":"mesh_gradient","params":{"blobs":4},"opacity":0.75},{"primitive":"orbital_rings","params":{"rings":5},"opacity":0.95},{"primitive":"crystalline_orb","params":{"radius_frac":0.24,"glow":true},"opacity":1}],"seed":7711,"title":"সবুজ গোলক পোস্টার"}

Now convert this requirement into exactly one JSON object:
"""


def build_director_prompt(user_requirement: str) -> str:
    """Tiny model-কে দেওয়া teaching prompt (system rules + few-shot + task)।"""
    requirement = (user_requirement or "").strip() or "(empty)"
    return _DIRECTOR_SYSTEM + json.dumps(requirement, ensure_ascii=False)


def extract_json(text: str) -> dict[str, Any]:
    """LLM output থেকে recipe JSON বের করে — fence বা balanced brace।"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty model output")
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidates = [fenced.group(1)] if fenced else []
    start = text.find("{")
    if start != -1:
        candidates.append(text[start : text.rfind("}") + 1])
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except (ValueError, TypeError) as exc:
            last_error = exc
            continue
        if isinstance(data, dict):
            return data
    raise ValueError(f"no JSON object found in model output ({last_error})")


def direct_with_llm(
    user_requirement: str,
    llm_call: Callable[[str], str],
) -> SceneRecipe:
    """LLM path: prompt → JSON → validate; যেকোনো ধাপে ব্যর্থ হলে rule fallback।"""
    try:
        raw = llm_call(build_director_prompt(user_requirement))
        recipe = validate_recipe(extract_json(raw))
        return recipe
    except Exception:
        # Tiny model ভুল দিলেও কাজ থামবে না — deterministic rule director-এ নামে।
        return direct(user_requirement)


# ---------------------------------------------------------------------------
# Router glue — cognitive_router flag-enabled হলে এই payload পায়
# ---------------------------------------------------------------------------
def build_visual_route(prompt: str) -> dict[str, Any]:
    """``CognitiveRouter.route``-এর procedural-visual payload (zero-cost)।"""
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
    }
