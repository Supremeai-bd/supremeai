"""Code-to-image service entry — prompt → SceneRecipe → PNG/SVG data URL।

HTTP layer (``core.api.routes.media``) আর mirror-এর ``/api/media/code-to-image``
relay দুটোই এই একটা function ডাকে, যাতে rendering contract এক জায়গায় থাকে:

* director (rule-based, zero-cost) prompt থেকে validated SceneRecipe বানায়;
* PNG পথে Playwright Chromium screenshot — backend না থাকলে সৎভাবে SVG-তে নামে
  (``RasterBackendUnavailable`` কখনো ভুয়া সাফল্য নয়, caller-এর কাছে স্পষ্ট);
* response shape chat client-এর সাথে মেলে: ``{dataUrl, mimeType, model, ...}``।

শুধু stdlib (render backend ছাড়া) — কোনো paid image API নয় (issue #7)।
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from .director import direct, understood_by_rules
from .render import RasterBackendUnavailable, render_png, render_svg
from .scene_recipe import Canvas

MODEL_NAME = "code-to-image (tiny-director-rules)"

#: chat client-এর aspect hints → canvas (director-এর default-এর সাথে মিলিয়ে)।
ASPECT_CANVASES: dict[str, tuple[int, int]] = {
    "1:1": (1080, 1080),
    "16:9": (1280, 720),
    "9:16": (720, 1280),
}

#: এর চেয়ে বড় canvas-এ screenshot খরচ বেশি — SVG-ই যথেষ্ট sharp (vector)।
_PNG_MAX_PIXELS = 1920 * 1080


def generate_code_to_image(
    prompt: str,
    aspect_ratio: str | None = None,
    prefer_png: bool = True,
    llm_call: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """prompt → code-to-image data URL + provenance (সবসময় আসল render)।

    বাংলা (#3280): দুই লেন — (১) **model-লেখা SVG** (``svg_author``): rule director যে অনুরোধ
    বোঝে না (keyword-hit নেই) সেখানে মডেল নিজে আঁকার কোড লেখে, sanitizer নিরাপদ করে;
    (২) rule director + primitives (deterministic, offline fallback)। মোড
    ``SUPREMEAI_SVG_AUTHOR``: ``fallback`` (default — শুধু না-বোঝা অনুরোধে), ``always``, ``off``।
    model-কল ব্যর্থ/অনুপস্থিত হলে সবসময় আগের rule আচরণ।
    """
    from .svg_author import compose_svg_with_llm, svg_authoring_mode

    recipe = direct(prompt or "")
    if aspect_ratio in ASPECT_CANVASES:
        width, height = ASPECT_CANVASES[aspect_ratio]
        recipe = replace(
            recipe,
            canvas=Canvas(width, height, recipe.canvas.background),
        )

    mode = svg_authoring_mode()
    wants_author = mode == "always" or (mode == "fallback" and not understood_by_rules(prompt or ""))
    if llm_call is not None and wants_author:
        authored = compose_svg_with_llm(
            prompt or "", llm_call, recipe.canvas.width, recipe.canvas.height
        )
        if authored is not None:
            svg = authored["svg"]
            return {
                "dataUrl": f"data:image/svg+xml;base64,{base64.b64encode(svg.encode('utf-8')).decode('ascii')}",
                "mimeType": "image/svg+xml",
                "model": authored["model"],
                "title": recipe.title,
                "primitives": ["llm_svg_author"],
            }

    mime_type = "image/svg+xml"
    raw: bytes = render_svg(recipe).encode("utf-8")
    pixels = recipe.canvas.width * recipe.canvas.height
    if prefer_png and pixels <= _PNG_MAX_PIXELS:
        try:
            raw = render_png(recipe)
            mime_type = "image/png"
        except RasterBackendUnavailable:
            # Chromium নেই/ভাঙা — SVG vector-ই deliver (ভুয়া PNG নয়)।
            pass

    return {
        "dataUrl": f"data:{mime_type};base64,{base64.b64encode(raw).decode('ascii')}",
        "mimeType": mime_type,
        "model": MODEL_NAME,
        "title": recipe.title,
        "primitives": [layer.primitive for layer in recipe.layers],
    }
