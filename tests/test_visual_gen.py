"""visual_gen — Zero-cost code-to-image / Tiny AI Brain (idea ledger #7, row 1).

Coverage:
  * SceneRecipe strict validation (unknown key/primitive/param reject);
  * rule director EN + বাংলা requirement → deterministic recipe;
  * teaching prompt + JSON extraction + LLM fallback;
  * every primitive → well-formed standalone SVG/HTML (stdlib XML parse);
  * PNG pixel assertion (hand-built PNGs) + backend availability honesty;
  * cognitive_router flag off ⇒ unchanged routing, on ⇒ procedural_visual lane;
  * economic_optimizer procedural decision = $0.00.
"""

from __future__ import annotations

import json
import struct
import xml.etree.ElementTree as ET
import zlib

import pytest

from core.brain.visual_gen import (
    PRIMITIVE_NAMES,
    RasterBackendUnavailable,
    RecipeError,
    build_director_prompt,
    build_visual_route,
    direct,
    direct_with_llm,
    extract_json,
    is_visual_request,
    png_has_visible_pixels,
    render_html,
    render_png,
    render_svg,
    validate_recipe,
    visual_gen_enabled,
)
from core.brain.visual_gen.scene_recipe import SCHEMA_VERSION

# ---------------------------------------------------------------------------
# Feature flag (rollback switch)
# ---------------------------------------------------------------------------


def test_flag_defaults_on_with_opt_out(monkeypatch):
    # owner policy 2026-12-21: free option = first priority → default ON।
    monkeypatch.delenv("SUPREMEAI_VISUAL_GEN", raising=False)
    assert visual_gen_enabled() is True
    # explicit opt-out = instant rollback switch
    monkeypatch.setenv("SUPREMEAI_VISUAL_GEN", "0")
    assert visual_gen_enabled() is False


def test_flag_env_turns_on(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_VISUAL_GEN", "1")
    assert visual_gen_enabled() is True
    monkeypatch.setenv("SUPREMEAI_VISUAL_GEN", "true")
    assert visual_gen_enabled() is True


def test_build_visual_route_is_zero_cost():
    route = build_visual_route("create an image of an orb")
    assert route["routing_mode"] == "procedural_visual"
    assert route["estimated_cost"] == 0.0
    assert route["execution"] == "core.brain.visual_gen.director.direct"
    assert "#7" in route["reasoning"]


# ---------------------------------------------------------------------------
# Requirement detection (EN + বাংলা)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "prompt",
    [
        "Generate an image of glowing rings",
        "Design a banner for my landing page",
        "একটা ছবি বানাও সবুজ গোলক নিয়ে",
        "ওয়ালপেপার ডিজাইন করো",
    ],
)
def test_is_visual_request_accepts_requirements(prompt):
    assert is_visual_request(prompt) is True


@pytest.mark.parametrize(
    "prompt",
    [
        "Summarize this request",
        "Debug why the worker crashes and plan a root cause fix strategy",
        "এই বাগটি ঠিক করো",
        "",
    ],
)
def test_is_visual_request_rejects_non_visual(prompt):
    assert is_visual_request(prompt) is False


# ---------------------------------------------------------------------------
# Rule director
# ---------------------------------------------------------------------------


def test_direct_english_maps_to_orb():
    recipe = direct("A glowing green crystal orb poster")
    names = [layer.primitive for layer in recipe.layers]
    assert "crystalline_orb" in names
    assert recipe.palette[0] == "#34D399"  # green → sovereign
    assert recipe.seed >= 0


def test_direct_bangla_maps_to_orb_and_rings():
    recipe = direct("সবুজ রঙের গোলক আর কক্ষপথের রিং দিয়ে পোস্টার বানাও")
    names = [layer.primitive for layer in recipe.layers]
    assert "crystalline_orb" in names or "orbital_rings" in names
    assert recipe.title


def test_direct_is_deterministic():
    a = direct("ocean waves background for a website")
    b = direct("ocean waves background for a website")
    assert a.to_dict() == b.to_dict()


def test_direct_roundtrips_through_validator():
    recipe = direct("sunset warm gradient banner")
    again = validate_recipe(recipe.to_dict())
    assert again.to_dict() == recipe.to_dict()


def test_direct_defaults_to_composition_without_keywords():
    recipe = direct("make something nice")
    assert len(recipe.layers) >= 1


# ---------------------------------------------------------------------------
# Strict recipe validation
# ---------------------------------------------------------------------------


def _base_recipe(**overrides):
    data = {
        "version": SCHEMA_VERSION,
        "canvas": {"width": 1280, "height": 720, "background": "#0A100E"},
        "palette": ["#34D399", "#F2C14E"],
        "layers": [{"primitive": "crystalline_orb", "params": {}, "opacity": 1.0}],
        "seed": 42,
        "title": "t",
    }
    data.update(overrides)
    return data


def test_validate_accepts_minimal_recipe():
    recipe = validate_recipe(_base_recipe())
    assert recipe.canvas.width == 1280
    assert recipe.layers[0].primitive == "crystalline_orb"


def test_validate_accepts_palette_name():
    recipe = validate_recipe(_base_recipe(palette="aurora"))
    assert recipe.palette[0] == "#34D399"


def test_validate_rejects_unknown_primitive():
    with pytest.raises(RecipeError, match="unknown primitive"):
        validate_recipe(_base_recipe(layers=[{"primitive": "hologram"}]))


def test_validate_rejects_unknown_root_key():
    with pytest.raises(RecipeError, match="unknown keys"):
        validate_recipe(_base_recipe(filter="sepia"))


def test_validate_rejects_unknown_param():
    with pytest.raises(RecipeError, match="unknown param"):
        validate_recipe(
            _base_recipe(
                layers=[{"primitive": "crystalline_orb", "params": {"sparkle": 3}}]
            )
        )


def test_validate_rejects_out_of_range_param():
    with pytest.raises(RecipeError, match="min"):
        validate_recipe(
            _base_recipe(
                layers=[{"primitive": "crystalline_orb", "params": {"facets": 1}}]
            )
        )


def test_validate_rejects_bad_canvas_and_color():
    with pytest.raises(RecipeError) as exc:
        validate_recipe(
            _base_recipe(canvas={"width": 99999, "height": 720, "background": "red"})
        )
    assert "canvas.width" in str(exc.value)
    assert "canvas.background" in str(exc.value)


def test_validate_collects_multiple_errors():
    with pytest.raises(RecipeError) as exc:
        validate_recipe(_base_recipe(version=99, seed="x"))
    assert len(exc.value.errors) >= 2


# ---------------------------------------------------------------------------
# Teaching prompt (tiny model) + JSON extraction
# ---------------------------------------------------------------------------


def test_director_prompt_carries_rules_and_requirement():
    prompt = build_director_prompt("green orb poster")
    assert "JSON object only" in prompt
    assert "photorealistic" in prompt
    assert "green orb poster" in prompt
    assert "বাংলা" in prompt  # bilingual few-shot


def test_extract_json_from_code_fence():
    raw = 'Sure!\n```json\n{"version": 1, "layers": []}\n```\nthanks'
    assert extract_json(raw) == {"version": 1, "layers": []}


def test_extract_json_from_bare_object():
    assert extract_json('{"a": 1} trailing') == {"a": 1}


def test_extract_json_rejects_garbage():
    with pytest.raises(ValueError, match="no JSON object"):
        extract_json("I could not help with that.")


def test_direct_with_llm_success_uses_model_recipe():
    model_output = json.dumps(_base_recipe())
    recipe = direct_with_llm("req", lambda _p: model_output)
    assert recipe.seed == 42


def test_direct_with_llm_falls_back_to_rules():
    recipe = direct_with_llm("glowing orb banner", lambda _p: "not json at all")
    assert "crystalline_orb" in [layer.primitive for layer in recipe.layers]


# ---------------------------------------------------------------------------
# Rendering: every primitive → well-formed SVG / standalone HTML
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", PRIMITIVE_NAMES)
def test_every_primitive_renders_valid_svg(name):
    recipe = validate_recipe(
        _base_recipe(
            layers=[
                {"primitive": "mesh_gradient", "params": {}, "opacity": 0.9},
                {"primitive": name, "params": {}, "opacity": 1.0},
            ]
        )
    )
    svg = render_svg(recipe)
    root = ET.fromstring(svg)  # well-formed XML or test fails
    assert root.tag.endswith("svg")
    assert len(svg) > 500
    assert recipe.canvas.background[1:] in svg or "rect" in svg


def test_render_svg_is_deterministic_for_same_recipe():
    recipe = direct("aurora background")
    assert render_svg(recipe) == render_svg(recipe)


def test_render_html_is_standalone():
    html_doc = render_html(direct("tech grid background"))
    assert html_doc.startswith("<!DOCTYPE html>")
    assert "<svg" in html_doc
    # কোনো external fetch নেই (xmlns namespace URL ব্যতীত)
    assert "<script" not in html_doc
    assert "<link" not in html_doc
    assert "<img" not in html_doc
    assert "issue #7" in html_doc


# ---------------------------------------------------------------------------
# PNG pixel assertion (hand-built PNGs — no backend needed)
# ---------------------------------------------------------------------------


def _build_png(width, height, pixel_fn) -> bytes:
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter: None
        for x in range(width):
            raw.extend(pixel_fn(x, y))

    def chunk(ctype: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + ctype
            + payload
            + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw)))
        + chunk(b"IEND", b"")
    )


def test_png_checker_flags_solid_image_as_empty():
    solid = _build_png(24, 16, lambda _x, _y: (10, 20, 30, 255))
    assert png_has_visible_pixels(solid) is False


def test_png_checker_accepts_gradient_image():
    gradient = _build_png(24, 16, lambda x, _y: (x * 10 % 255, 80, 200, 255))
    assert png_has_visible_pixels(gradient) is True


def test_png_checker_rejects_non_png():
    with pytest.raises(ValueError, match="signature"):
        png_has_visible_pixels(b"not a png at all")


def test_render_png_rejects_unknown_backend():
    with pytest.raises(ValueError, match="unknown raster backend"):
        render_png(direct("orb"), backend="definitely-not-real")


def test_render_png_backend_honesty():
    """Backend না থাকলে সৎ error; থাকলে আসলেই non-blank PNG।

    playwright আমাদের declared dep (core/pyproject.toml) — নতুন manifest
    ছাড়াই raster path; এখানে শুধু availability-র সৎ আচরণ যাচাই হয়।
    """
    try:
        import playwright  # noqa: F401

        have_backend = True
    except ImportError:
        have_backend = False

    recipe = direct("glowing green orb on dark background")
    if not have_backend:
        with pytest.raises(RasterBackendUnavailable, match="playwright"):
            render_png(recipe)
    else:
        png = render_png(recipe, backend="auto")
        assert png_has_visible_pixels(png)


# ---------------------------------------------------------------------------
# Router + optimizer wiring (heavy core deps → skip when absent)
# ---------------------------------------------------------------------------


def test_router_flag_off_keeps_existing_routing(monkeypatch):
    pytest.importorskip("pydantic_settings")
    pytest.importorskip("sqlalchemy")
    from core.brain.cognitive_router import CognitiveRouter

    # explicit opt-out (=0) — rollback path; default (unset) is now ON
    monkeypatch.setenv("SUPREMEAI_VISUAL_GEN", "0")

    import asyncio

    result = asyncio.run(
        CognitiveRouter().route("create an image of an orb", user_id="visual-test")
    )
    assert result["routing_mode"] != "procedural_visual"


def test_router_flag_on_routes_visual_requests(monkeypatch):
    pytest.importorskip("pydantic_settings")
    pytest.importorskip("sqlalchemy")
    from core.brain.cognitive_router import CognitiveRouter

    monkeypatch.setenv("SUPREMEAI_VISUAL_GEN", "1")

    import asyncio

    result = asyncio.run(
        CognitiveRouter().route("create an image of an orb", user_id="visual-test")
    )
    assert result["routing_mode"] == "procedural_visual"
    assert result["estimated_cost"] == 0.0


def test_router_ignores_non_visual_even_when_flag_on(monkeypatch):
    pytest.importorskip("pydantic_settings")
    pytest.importorskip("sqlalchemy")
    from core.brain.cognitive_router import CognitiveRouter

    monkeypatch.setenv("SUPREMEAI_VISUAL_GEN", "1")

    import asyncio

    result = asyncio.run(
        CognitiveRouter().route("Summarize this request", user_id="visual-test")
    )
    assert result["routing_mode"] == "direct"


def test_economic_optimizer_procedural_decision_is_free():
    pytest.importorskip("pydantic_settings")
    pytest.importorskip("sqlalchemy")
    # import-namespace guard: canonical `core.X` path, no bare `brain.` sibling.
    from core.brain.economic_optimizer import EconomicOptimizer

    decision = EconomicOptimizer.procedural_visual_decision()
    assert decision.provider == "procedural-visual"
    assert decision.estimated_cost == 0.0
    assert "no paid image API" in decision.reasoning


# ---------------------------------------------------------------------------
# flower_bloom + code-to-image service (chat "ছবি বানাও" — আসল ছবির root fix)
# ---------------------------------------------------------------------------


def test_flower_prompt_en_uses_flower_bloom_with_backdrop():
    recipe = direct("draw a sunflower image")
    names = [layer.primitive for layer in recipe.layers]
    assert "flower_bloom" in names
    assert names[0] == "mesh_gradient"  # soft backdrop first (painter's order)
    assert names[-1] == "flower_bloom"  # bloom foreground on top
    assert "#F472B6" in recipe.palette  # garden palette (pink petals)


def test_flower_prompt_bn_uses_flower_bloom_garden_palette():
    recipe = direct("একটা ফুলের ছবি বানাও")
    names = [layer.primitive for layer in recipe.layers]
    assert "flower_bloom" in names
    assert "#F472B6" in recipe.palette


def test_flower_bloom_renders_deterministic_petals():
    from core.brain.visual_gen.primitives import render_primitive, resolve_palette

    palette = resolve_palette("garden")
    params = {
        "petals": 8,
        "bloom_frac": 0.3,
        "cx_frac": 0.5,
        "cy_frac": 0.42,
        "stem": True,
    }
    first = render_primitive("flower_bloom", 1280, 720, palette, 42, params, "t_")
    second = render_primitive("flower_bloom", 1280, 720, palette, 42, params, "t_")
    assert first == second  # একই seed → একই output (deterministic)
    assert first.count("<ellipse") >= 8  # পাপড়ি (+ভেতরের চক্র + পাতা)
    assert "<path" in first  # ডাঁটা


def test_code_to_image_service_returns_real_image():
    import base64

    from core.brain.visual_gen import generate_code_to_image

    result = generate_code_to_image("a beautiful sunflower", "1:1")
    assert result["model"] == "code-to-image (tiny-director-rules)"
    assert "flower_bloom" in result["primitives"]
    assert result["dataUrl"].startswith("data:image/")
    raw = base64.b64decode(result["dataUrl"].split(",", 1)[1])
    is_png = raw.startswith(b"\x89PNG")
    is_svg = b"<svg" in raw[:200]
    assert is_png or is_svg
    if is_svg:
        ET.fromstring(raw.decode("utf-8"))  # well-formed standalone SVG


# ---------------------------------------------------------------------------
# বাংলা (#3277): scene primitive — "সূর্যাস্তের ছবি" abstract sunburst emblem নয়,
# code-drawn sunset দৃশ্য হতে হবে (owner-এর code-to-image পরিকল্পনা, issue #7)।
# ---------------------------------------------------------------------------
_SUNSET_PROMPTS = (
    "একটি সুন্দর সূর্যাস্তের ছবি তৈরি করো",
    "Create an image of a beautiful sunset",
    "সূর্যোদয়ের ছবি আঁকো",
    "a calm dusk landscape",
)


@pytest.mark.parametrize("prompt", _SUNSET_PROMPTS)
def test_direct_sunset_requests_map_to_sunset_scene(prompt):
    from core.brain.visual_gen.primitives import resolve_palette

    recipe = direct(prompt)
    names = [layer.primitive for layer in recipe.layers]
    assert names[0] == "sunset_scene", names
    assert "sunburst" not in names, names
    assert tuple(recipe.palette) == resolve_palette("sunset")


def test_direct_sunburst_logo_keeps_abstract_emblem():
    names = [layer.primitive for layer in direct("design a sunburst logo").layers]
    assert "sunburst" in names
    assert "sunset_scene" not in names


def test_direct_sunset_scene_outranks_other_scored_primitives():
    names = [layer.primitive for layer in direct("sunset warm gradient banner").layers]
    assert names[0] == "sunset_scene", names


def _sunset_svg(params: dict | None = None) -> ET.Element:
    from dataclasses import replace

    base = direct("Create an image of a beautiful sunset")
    layer = replace(base.layers[0], params={**base.layers[0].params, **(params or {})})
    root = ET.fromstring(render_svg(replace(base, layers=(layer,))))
    return root


def test_sunset_scene_svg_has_sky_sun_hills_and_water():
    from core.brain.visual_gen.primitives import PRIMITIVES

    svg = _sunset_svg()
    ns = "{http://www.w3.org/2000/svg}"
    ids = {el.get("id") for el in svg.iter() if el.get("id")}
    # আকাশের gradient + দিগন্তে clip হওয়া সূর্য (disk + glow) + পাহাড়ের silhouette
    assert any(i.endswith("sky") for i in ids)
    assert any(i.endswith("disk") for i in ids) and any(i.endswith("glow") for i in ids)
    assert any(i.endswith("skyclip") for i in ids)
    assert len(list(svg.iter(f"{ns}polygon"))) >= 2
    # পানি ও সূর্যের reflection streaks (default streaks সংখ্যক rect)
    streaks = PRIMITIVES["sunset_scene"]["params"]["streaks"]["default"]
    assert len(list(svg.iter(f"{ns}rect"))) >= streaks + 14
    assert len(list(svg.iter(f"{ns}circle"))) >= 2


def test_sunset_scene_land_variant_has_no_water():
    svg = _sunset_svg({"water": False})
    ids = {el.get("id") for el in svg.iter() if el.get("id")}
    assert any(i.endswith("la") for i in ids), ids
    assert not any(i.endswith("wa") for i in ids), ids


def test_sunset_scene_render_is_deterministic():
    recipe = direct("একটি সুন্দর সূর্যাস্তের ছবি তৈরি করো")
    assert render_svg(recipe) == render_svg(recipe)


def test_director_teaching_prompt_knows_sunset_scene():
    prompt = build_director_prompt("একটি সুন্দর সূর্যাস্তের ছবি তৈরি করো")
    assert "sunset_scene" in prompt
    assert "never sunburst" in prompt
