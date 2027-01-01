"""svg_author — model-লেখা SVG lane (issue #3280): sanitizer allowlist + service mode-নিয়ম।

বাংলা মন্তব্য: owner-এর লক্ষ্য — user-এর যেকোনো অনুরোধ বুঝে সেই অনুযায়ী ছবি। rule director
শুধু catalog-এর primitive জানে; না-বোঝা অনুরোধে মডেল নিজে SVG কোড লেখে, আর এই টেস্ট-ফাইল
নিশ্চিত করে যে (ক) নিরাপদ SVG পাস করে, (খ) অনিরাপদ/অতিরিক্ত ইনপুট সম্পূর্ণ প্রত্যাখ্যাত হয়,
(গ) service fallback/always/off মোডে ঠিক লেন বেছে নেয় এবং model ব্যর্থ হলে rule-এ নামে।
"""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET

import pytest

from core.brain.visual_gen import (
    build_svg_author_prompt,
    compose_svg_with_llm,
    generate_code_to_image,
    sanitize_authored_svg,
    svg_authoring_mode,
    understood_by_rules,
)
from core.brain.visual_gen import svg_author as mod

VALID_SVG = (
    '<svg viewBox="0 0 1280 720" xmlns="http://www.w3.org/2000/svg">'
    "<defs><linearGradient id=\"sky\"><stop offset=\"0\" stop-color=\"#1a1a4a\"/>"
    '<stop offset="1" stop-color="#ff8c42"/></linearGradient>'
    '<clipPath id="horizon"><rect x="0" y="0" width="1280" height="500"/></clipPath></defs>'
    '<rect width="1280" height="720" fill="url(#sky)"/>'
    '<circle cx="640" cy="300" r="80" fill="#ffd27f" opacity="0.9"/>'
    '<g clip-path="url(#horizon)"><path d="M0 500 L300 380 L640 520 L1280 420 L1280 720 L0 720 Z" '
    'fill="#2b1d0e" transform="rotate(0 640 360)"/></g>'
    '<text x="40" y="60" font-size="24" font-family="sans-serif" text-anchor="start">hello</text>'
    "</svg>"
)

UNSAFE_SVGS = {
    "script": '<svg><script>alert(1)</script></svg>',
    "event_handler": '<svg><rect onload="x()" width="1" height="1"/></svg>',
    "foreign_object": '<svg><foreignObject><div/></foreignObject></svg>',
    "external_image": '<svg><image href="http://evil.example/x.png"/></svg>',
    "external_url_fill": '<svg><rect fill="url(http://evil.example/x.svg#p)"/></svg>',
    "external_use": '<svg><use href="http://evil.example/#x"/></svg>',
    "anchor": '<svg><a href="http://evil.example">x</a></svg>',
    "style_element": "<svg><style>@import url(http://evil.example)</style></svg>",
    "style_attribute": '<svg><rect style="fill:url(http://evil.example)"/></svg>',
    "doctype_entity": '<!DOCTYPE svg [<!ENTITY a "b">]><svg><rect/></svg>',
    "malformed": "<svg><rect></svg>",
    "not_svg": "here is your picture",
    "opacity_out_of_range": '<svg><rect opacity="7"/></svg>',
    "huge_coordinate": '<svg><rect x="1e9"/></svg>',
    "bad_transform": '<svg><rect transform="expression(alert(1))"/></svg>',
    "unknown_tag": "<svg><animate attributeName=\"x\"/></svg>",
    "unknown_attr": '<svg><rect something=\"1\"/></svg>',
    "non_svg_namespace": '<html xmlns="http://www.w3.org/1999/xhtml"><body/></html>',
}


@pytest.mark.parametrize("name", sorted(UNSAFE_SVGS))
def test_sanitizer_rejects_unsafe_input(name):
    assert sanitize_authored_svg(UNSAFE_SVGS[name], 1280, 720) is None, name


def test_sanitizer_accepts_safe_svg_with_our_root():
    out = sanitize_authored_svg(VALID_SVG, 1280, 720, aria_label="a cat on a roof")
    assert out is not None
    root = ET.fromstring(out)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert root.get("viewBox") == "0 0 1280 720"  # মডেলের কোঅর্ডিনেট-সিস্টেম অক্ষত
    assert root.get("width") == "1280" and root.get("height") == "720"
    assert root.get("aria-label") == "a cat on a roof"
    assert out.startswith("<svg xmlns=")  # ns0: prefix নয়
    assert 'fill="url(#sky)"' in out and 'clip-path="url(#horizon)"' in out


def test_sanitizer_enforces_element_cap(monkeypatch):
    monkeypatch.setattr(mod, "MAX_ELEMENTS", 5)
    many = "<svg>" + "".join(f'<rect x="{i}"/>' for i in range(6)) + "</svg>"
    assert sanitize_authored_svg(many, 1280, 720) is None


def test_sanitizer_enforces_byte_cap(monkeypatch):
    monkeypatch.setattr(mod, "MAX_BYTES", 50)
    assert sanitize_authored_svg(VALID_SVG, 1280, 720) is None


def test_mode_env_parsing(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_SVG_AUTHOR", raising=False)
    assert svg_authoring_mode() == "fallback"
    monkeypatch.setenv("SUPREMEAI_SVG_AUTHOR", "always")
    assert svg_authoring_mode() == "always"
    monkeypatch.setenv("SUPREMEAI_SVG_AUTHOR", "nonsense")
    assert svg_authoring_mode() == "fallback"


def test_understood_by_rules():
    assert understood_by_rules("একটা লাল গোলাপ ফুলের ছবি বানাও") is True
    assert understood_by_rules("a cat sitting on a roof") is False


def test_prompt_carries_request_and_rules():
    prompt = build_svg_author_prompt("একটি বিড়াল ছাদে বসে আছে", 1280, 720)
    assert "একটি বিড়াল ছাদে বসে আছে" in prompt
    assert "NEVER use" in prompt and "viewBox=\"0 0 1280 720\"" in prompt


def _fake_llm(reply: str, calls: list | None = None):
    def _call(prompt: str) -> str:
        if calls is not None:
            calls.append(prompt)
        return reply

    return _call


def test_compose_returns_sanitized_svg_and_model():
    calls: list = []
    out = compose_svg_with_llm("a cat on a roof", _fake_llm(f"```svg\n{VALID_SVG}\n```", calls), 1280, 720)
    assert out is not None and out["model"] == mod.MODEL_NAME
    assert out["svg"].startswith("<svg xmlns=") and "<script" not in out["svg"]
    assert len(calls) == 1 and "a cat on a roof" in calls[0]


@pytest.mark.parametrize(
    "reply", ["", "I cannot draw that.", "<svg><script>x()</script></svg>"]
)
def test_compose_rejects_unusable_model_output(reply):
    assert compose_svg_with_llm("a cat", _fake_llm(reply), 1280, 720) is None


def test_compose_swallows_model_exception():
    def _boom(_prompt: str) -> str:
        raise RuntimeError("provider down")

    assert compose_svg_with_llm("a cat", _boom, 1280, 720) is None


def test_compose_ignores_empty_requirement():
    assert compose_svg_with_llm("   ", _fake_llm(VALID_SVG), 1280, 720) is None


# ---------------------------------------------------------------------------
# service — কোন অনুরোধ কোন লেনে যায়
# ---------------------------------------------------------------------------
UNKNOWN_PROMPT = "একটি বিড়াল ছাদে বসে আছে — এর ছবি বানাও"
KNOWN_PROMPT = "একটা লাল গোলাপ ফুলের ছবি বানাও"  # main-এর catalog-এ জানা (ফুল) — #3278-এর উপর নির্ভরশীল নয়


def _decoded_svg(result: dict) -> str:
    return base64.b64decode(result["dataUrl"].split(",", 1)[1]).decode("utf-8")


def test_service_fallback_mode_known_prompt_stays_on_rules(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_SVG_AUTHOR", "fallback")
    calls: list = []
    out = generate_code_to_image(KNOWN_PROMPT, llm_call=_fake_llm(VALID_SVG, calls))
    assert out["model"] == "code-to-image (tiny-director-rules)"
    assert "flower_bloom" in out["primitives"]
    assert calls == [], "জানা অনুরোধে model-কল নেই — deterministic rule-ই যথেষ্ট"


def test_service_fallback_mode_unknown_prompt_uses_llm_author(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_SVG_AUTHOR", "fallback")
    calls: list = []
    out = generate_code_to_image(UNKNOWN_PROMPT, llm_call=_fake_llm(VALID_SVG, calls))
    assert out["model"] == mod.MODEL_NAME
    assert out["primitives"] == ["llm_svg_author"]
    assert out["mimeType"] == "image/svg+xml"
    assert UNKNOWN_PROMPT[:20] in _decoded_svg(out)  # aria-label = user-এর অনুরোধ
    assert len(calls) == 1


def test_service_falls_back_to_rules_when_model_fails(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_SVG_AUTHOR", "fallback")

    def _boom(_prompt: str) -> str:
        raise RuntimeError("provider down")

    out = generate_code_to_image(UNKNOWN_PROMPT, llm_call=_boom)
    assert out["model"] == "code-to-image (tiny-director-rules)"
    assert out["primitives"] == ["mesh_gradient", "crystalline_orb"]  # আগের default composition


def test_service_without_llm_call_is_unchanged(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_SVG_AUTHOR", "fallback")
    out = generate_code_to_image(UNKNOWN_PROMPT)
    assert out["model"] == "code-to-image (tiny-director-rules)"


def test_service_always_mode_uses_llm_even_for_known_prompts(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_SVG_AUTHOR", "always")
    out = generate_code_to_image(KNOWN_PROMPT, llm_call=_fake_llm(VALID_SVG))
    assert out["model"] == mod.MODEL_NAME


def test_service_off_mode_never_calls_model(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_SVG_AUTHOR", "off")
    calls: list = []
    out = generate_code_to_image(UNKNOWN_PROMPT, llm_call=_fake_llm(VALID_SVG, calls))
    assert out["model"] == "code-to-image (tiny-director-rules)"
    assert calls == []
