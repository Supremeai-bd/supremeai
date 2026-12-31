"""gateway/service/media_routes.py — zero-cost code-to-image (`/api/v1/media/code-to-image`).

বাংলা (#3191 ফলো-আপ): mirror-এর `/api/media/code-to-image` relay এই পাথে আসে
(SUPREMEAI_CORE_URL = এই gateway)। core অ্যাপের `apps/core/api/routes/media.py`-র
একই চুক্তি: prompt → Tiny Brain SceneRecipe → PNG (Chromium থাকলে) / honest SVG
data URL — কোনো paid image API নয় (issue #7)। rendering নিজেই `core.brain.visual_gen`
(gateway ইমেজে core/ ship থাকে — image_generation.py-এর protocol-মিরর নীতির বাইরে
এটি সরাসরি একই প্যাকেজের public পাথ, rbac.py-এর `core.security`-facade প্রসিদ্ধি)।
Playwright screenshot sync হলে event loop আটকায় না — thread-এ চালানো হয়।
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

logger = logging.getLogger("supremeai.gateway")

router = APIRouter(prefix="/api/v1/media", tags=["media"])

#: core-রুটের হুবহু চুক্তি-সীমা (apps/core/api/routes/media.py)।
_CODE_TO_IMAGE_ASPECTS = {"1:1", "16:9", "9:16"}
_MAX_PROMPT_CHARS = 1000


class CodeToImageRequest(BaseModel):
    prompt: str
    aspectRatio: str | None = None


@router.post("/code-to-image")
async def code_to_image(request: CodeToImageRequest) -> dict:
    """Zero-cost code-to-image — core-র হ্যান্ডলারের চুক্তি-টুইন (issue #7)।"""
    prompt = (request.prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt is required.")
    if len(prompt) > _MAX_PROMPT_CHARS:
        raise HTTPException(status_code=400, detail="prompt is too long.")
    aspect = (
        request.aspectRatio if request.aspectRatio in _CODE_TO_IMAGE_ASPECTS else None
    )

    def _build() -> dict:
        # বাংলা: lazy import — gateway বুট হালকা থাকে; core/ ইমেজে ship থাকে।
        from core.brain.visual_gen.service import generate_code_to_image

        return generate_code_to_image(prompt, aspect)

    return await asyncio.to_thread(_build)
