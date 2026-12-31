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
from dataclasses import replace
from typing import Any

from .director import direct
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
) -> dict[str, Any]:
    """prompt → code-to-image data URL + provenance (সবসময় আসল render)।"""
    recipe = direct(prompt or "")
    if aspect_ratio in ASPECT_CANVASES:
        width, height = ASPECT_CANVASES[aspect_ratio]
        recipe = replace(
            recipe,
            canvas=Canvas(width, height, recipe.canvas.background),
        )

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
