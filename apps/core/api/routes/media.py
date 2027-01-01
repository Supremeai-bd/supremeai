import asyncio
import logging
import os
import uuid

from core.config import settings
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from storage.r2_storage_client import R2StorageClient, StorageNotConfiguredError

logger = logging.getLogger(__name__)

# বাংলা মন্তব্য: ক্লায়েন্টের জন্য প্রে-সাইনড আপলোড ইউআরএল জেনারেট করার এন্ডপয়েন্ট।

router = APIRouter(prefix="/api/v1/media", tags=["media"])
storage_client = R2StorageClient()


class UploadRequest(BaseModel):
    file_name: str
    file_type: str
    folder: str = "skills_bundles"


# বাংলা মন্তব্য: রিয়েল অথরাইজেশন টোকেন ডিপেন্ডেন্সি এখানে ইন্টিগ্রেট করা হবে।
# টেস্ট সহজে পাস করানোর জন্য এটি একটি মক ইউজার রিটার্ন করছে।
async def get_current_user():
    return {"id": "user_123"}


@router.post("/generate-upload-url")
async def get_upload_url(request: UploadRequest, user=Depends(get_current_user)):
    safe_filename = f"{request.folder}/{user['id']}_{uuid.uuid4().hex}_{request.file_name}"

    try:
        upload_url = storage_client.generate_presigned_upload_url(
            object_name=safe_filename, file_type=request.file_type
        )
    except StorageNotConfiguredError as exc:
        # বাংলা মন্তব্য: ভুয়া mock URL-এর বদলে সৎ 503 — স্টোরেজ কনফিগার নেই (audit B-01)।
        raise HTTPException(
            status_code=503,
            detail=(
                "Object storage is not configured — uploads are unavailable. "
                "Set R2_ACCOUNT_ID, R2_ACCESS_KEY and R2_SECRET_KEY."
            ),
        ) from exc

    if not upload_url:
        raise HTTPException(status_code=500, detail="Could not generate upload URL")

    return {
        "upload_url": upload_url,
        "file_path": safe_filename,
        "public_url": f"{getattr(settings, 'r2_public_url', 'https://pub-your-r2.dev')}/{safe_filename}",
    }


class CodeToImageRequest(BaseModel):
    prompt: str
    aspectRatio: str | None = None


#: model-লেখা SVG lane-এর সর্বোচ্চ অপেক্ষা (gateway-রুটের চুক্তি-টুইন)।
_AUTHOR_TIMEOUT_S = float(os.getenv("CODE_TO_IMAGE_AUTHOR_TIMEOUT_S", "40"))


def _author_llm_call():
    """ModelRouter-ভিত্তিক এক-শট কল (lazy); router না থাকলে/mode off হলে ``None``।"""
    try:
        from core.brain.visual_gen.svg_author import default_llm_call, svg_authoring_mode

        return default_llm_call() if svg_authoring_mode() != "off" else None
    except Exception:  # noqa: BLE001 — লেন ঐচ্ছিক, কখনো রুট ভাঙবে না
        return None


_CODE_TO_IMAGE_ASPECTS = {"1:1", "16:9", "9:16"}


@router.post("/code-to-image")
async def code_to_image(request: CodeToImageRequest, user=Depends(get_current_user)):
    """Zero-cost code-to-image (issue #7): prompt → Tiny Brain SceneRecipe → PNG/SVG।

    Paid image API নয়, কোনো API key লাগে না — director + renderer দুটোই
    deterministic কোড। Mirror-এর ``/api/media/code-to-image`` এখানে relay করে;
    chat client-এর tier-2 (Gemini key না থাকলে) এটাই আসল ছবি দেয়।
    """
    prompt = (request.prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt is required.")
    if len(prompt) > 1000:
        raise HTTPException(status_code=400, detail="prompt is too long.")
    aspect = request.aspectRatio if request.aspectRatio in _CODE_TO_IMAGE_ASPECTS else None

    def _build(llm_call) -> dict:
        from core.brain.visual_gen.service import generate_code_to_image

        return generate_code_to_image(prompt, aspect, llm_call=llm_call)

    # বাংলা (#3280): gateway-রুটের চুক্তি-টুইন — rule না-বোঝা অনুরোধে model-লেখা SVG lane,
    # bounded timeout; ব্যর্থতায় rule fallback।
    llm_call = _author_llm_call()
    if llm_call is not None:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(_build, llm_call), timeout=_AUTHOR_TIMEOUT_S
            )
        except Exception as exc:  # noqa: BLE001 — TimeoutError-সহ যেকোনো ব্যর্থতা: নিচে deterministic fallback
            logger.warning(
                "code-to-image: llm svg-author failed (%s); rule fallback",
                type(exc).__name__,
            )
    return await asyncio.to_thread(_build, None)
