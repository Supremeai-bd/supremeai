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
import os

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


#: model-লেখা SVG lane-এর সর্বোচ্চ অপেক্ষা — এর বেশি হলে rule fallback।
_AUTHOR_TIMEOUT_S = float(os.getenv("CODE_TO_IMAGE_AUTHOR_TIMEOUT_S", "40"))


def _author_llm_call():
    """ModelRouter-ভিত্তিক এক-শট কল (lazy); router না থাকলে/mode off হলে ``None``।"""
    try:
        from core.brain.visual_gen.svg_author import (
            default_llm_call,
            svg_authoring_mode,
        )

        return default_llm_call() if svg_authoring_mode() != "off" else None
    except Exception:  # noqa: BLE001 — লেন ঐচ্ছিক, কখনো রুট ভাঙবে না
        return None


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

    def _build(llm_call) -> dict:
        # বাংলা: lazy import — gateway বুট হালকা থাকে; core/ ইমেজে ship থাকে।
        from core.brain.visual_gen.service import generate_code_to_image

        return generate_code_to_image(prompt, aspect, llm_call=llm_call)

    # বাংলা (#3280): rule director না-বোঝা অনুরোধে model-লেখা SVG lane — bounded timeout;
    # timeout/ব্যর্থতায় সবসময় deterministic rule fallback (কখনো ভুয়া সাফল্য নয়)।
    llm_call = _author_llm_call()
    if llm_call is not None:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(_build, llm_call), timeout=_AUTHOR_TIMEOUT_S
            )
        except asyncio.TimeoutError:
            logger.warning("code-to-image: llm svg-author timed out (%ss); rule fallback", _AUTHOR_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 — ছবির অনুরোধ কখনো এখানেই থেমে থাকবে না
            logger.warning("code-to-image: llm svg-author failed (%s); rule fallback", type(exc).__name__)
    return await asyncio.to_thread(_build, None)
