"""gateway/service/image_generation.py — OpenAI-compatible image generation (HF-backed).

বাংলা: `/v1/images/generations` parity গ্যাপ বন্ধ করে। আসল জেনারেশন
HuggingFace Inference API দিয়ে (core/tools/media/image_generator.py-এর
HFImageGenerator-এর সাথে আচরণ-সামঞ্জস্য: 503 model-loading retry, কী ছাড়া
স্পষ্ট ব্যর্থতা)। গেটওয়ে ইমেজে core ইমপোর্ট হয় না — তাই protocol-স্তরে
মিরর, কোড-কপি নয় (contract: HF inference `{"inputs": prompt}` → image bytes)।

সততা-মতবাদ: কী কনফিগার না থাকলে কখনো বানানো ছবি বা mock নয় — স্পষ্ট
503 `image_generation_unavailable`। রেসপন্স `model` ফিল্ডে সত্যিকারের
জেনারেটর-মডেলের নাম থাকে।
"""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass

from .image_cache import PromptImageCache, cache_enabled, cache_key
from .pool import configured_provider_key, primary_key_env

# বাংলা (adoption Part 6): prompt→image cache, flag OFF default — OFF থাকলে
# নিচের `_IMAGE_CACHE` কখনো ছোঁয়া হয় না, আচরণ হুবহু আগের মতো।
_IMAGE_CACHE = PromptImageCache()

DEFAULT_MODEL = "stabilityai/stable-diffusion-xl-base-1.0"
MAX_PROMPT_CHARS = 1500
MAX_IMAGES_PER_REQUEST = 4
REQUEST_TIMEOUT_S = 60.0

# বাংলা: 503 বার্তাগুলো public contract — app.py এই tuple-টিই allowlist হিসেবে ব্যবহার করে (issue #1840),
# তাই টেক্সট একবারই সংজ্ঞায়িত। key-এর env-নাম pool.PREFIX_MAP থেকে আসে।
_HF_KEY_ENV = primary_key_env("huggingface")
MSG_NOT_CONFIGURED = (
    "image generation is not configured on this deployment "
    f"(set {_HF_KEY_ENV} to enable HuggingFace-backed generation)"
)
MSG_KEY_REJECTED = f"{_HF_KEY_ENV} was rejected by HuggingFace (401)"
MSG_MODEL_LOADING = "HuggingFace model is still loading (503)"
MSG_NON_IMAGE = "HuggingFace returned a non-image payload"
MSG_UPSTREAM_UNREACHABLE = "HuggingFace is unreachable right now (network error); please retry shortly"
PUBLIC_UNAVAILABLE_MESSAGES = (
    MSG_NOT_CONFIGURED,
    MSG_KEY_REJECTED,
    MSG_MODEL_LOADING,
    MSG_NON_IMAGE,
    MSG_UPSTREAM_UNREACHABLE,
)


class ImageGenerationUnavailable(RuntimeError):
    """প্রদানকারী কনফিগার নেই বা অরিচেয়েবল — 503, স্পষ্ট কারণসহ।"""


@dataclass(frozen=True)
class GeneratedImage:
    b64_json: str
    model: str


def _api_key() -> str:
    return configured_provider_key("huggingface")


def _validate(prompt: object, n: object) -> tuple[str, int]:
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a non-empty string")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"prompt exceeds {MAX_PROMPT_CHARS} characters")
    count = 1
    if n is not None:
        if isinstance(n, bool) or not isinstance(n, int) or not (1 <= n <= MAX_IMAGES_PER_REQUEST):
            raise ValueError(f"n must be an integer between 1 and {MAX_IMAGES_PER_REQUEST}")
        count = n
    return prompt.strip(), count


async def _hf_generate_once(
    prompt: str,
    model: str,
    api_key: str,
    transport=None,
) -> bytes:
    """একবার HF inference call (503 model-loading retry সহ)। transport = test seam।"""
    import httpx  # lazy: unconfigured path চাইলে httpx ছাড়াই 503 দেয়

    url = f"https://api-inference.huggingface.co/models/{model}"
    headers = {"Authorization": f"Bearer {api_key}"}
    payload = {"inputs": prompt}

    async def _post(client: httpx.AsyncClient):
        return await client.post(url, headers=headers, json=payload)

    # বাংলা মন্তব্য (2027-01-02, api-blue log 18:21Z): DNS/connect/timeout-এর মতো transport-level
    # ব্যর্থতা আগে ধরা পড়ত না — route-এ unhandled ASGI 500 + traceback হতো। এখন নিয়ন্ত্রিত 503।
    try:
        if transport is not None:
            async with httpx.AsyncClient(transport=transport, timeout=REQUEST_TIMEOUT_S) as client:
                response = await _post(client)
                if response.status_code == 503:
                    response = await _post(client)
        else:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_S) as client:
                response = await _post(client)
                if response.status_code == 503:
                    # মডেল লোড হচ্ছে — core generator-এর মতো একবার সংক্ষিপ্ত অপেক্ষা।
                    try:
                        estimated = float(response.json().get("estimated_time", 20.0))
                    except Exception:
                        estimated = 20.0
                    await asyncio.sleep(min(estimated, 30.0))
                    response = await _post(client)
    except httpx.RequestError as exc:
        raise ImageGenerationUnavailable(MSG_UPSTREAM_UNREACHABLE) from exc

    if response.status_code == 401:
        raise ImageGenerationUnavailable(MSG_KEY_REJECTED)
    if response.status_code == 503:
        raise ImageGenerationUnavailable(MSG_MODEL_LOADING)
    if response.status_code != 200:
        raise ImageGenerationUnavailable(
            f"HuggingFace image generation failed (HTTP {response.status_code})"
        )
    content_type = response.headers.get("content-type", "")
    if "image" not in content_type and not response.content.startswith(
        (b"\x89PNG", b"\xff\xd8\xff", b"RIFF", b"GIF8")
    ):
        # মডেল লোডিং/এরর JSON এসেছে ছবির বদলে — বানানো সাফল্য নয়।
        raise ImageGenerationUnavailable(MSG_NON_IMAGE)
    return response.content


async def generate_images(
    prompt: object,
    model: str | None = None,
    n: object = None,
    *,
    transport=None,
) -> list[GeneratedImage]:
    """prompt → n টি ছবি (b64)। ValueError = 400; ImageGenerationUnavailable = 503।"""
    clean_prompt, count = _validate(prompt, n)
    api_key = _api_key()
    if not api_key:
        raise ImageGenerationUnavailable(MSG_NOT_CONFIGURED)
    resolved_model = (model or "").strip() or DEFAULT_MODEL
    if len(resolved_model) > 200 or "/" not in resolved_model:
        raise ValueError("model must be a HuggingFace model id like 'org/name'")

    # বাংলা (adoption Part 6): cache ON হলে একই (prompt, model, n) পুনরায় HF
    # call ছাড়াই ফেরত — quota + latency বাঁচে। শুধু সফল generation-ই put হয়।
    cache = _IMAGE_CACHE if cache_enabled() else None
    key = cache_key(clean_prompt, resolved_model, count) if cache is not None else None
    if cache is not None and key:
        hit = cache.get(key)
        if hit:
            return [GeneratedImage(b64_json=b64, model=resolved_model) for b64 in hit]

    images: list[GeneratedImage] = []
    for _ in range(count):
        content = await _hf_generate_once(clean_prompt, resolved_model, api_key, transport)
        images.append(
            GeneratedImage(
                b64_json=base64.b64encode(content).decode("ascii"),
                model=resolved_model,
            )
        )
    if cache is not None and key:
        cache.put(key, tuple(image.b64_json for image in images))
    return images


def build_response(images: list[GeneratedImage], *, created: int) -> dict:
    """OpenAI `/v1/images/generations` response body (b64_json)।"""
    return {
        "created": created,
        "data": [{"b64_json": image.b64_json} for image in images],
        "model": images[0].model if images else DEFAULT_MODEL,
    }


__all__ = [
    "DEFAULT_MODEL",
    "GeneratedImage",
    "ImageGenerationUnavailable",
    "build_response",
    "generate_images",
]
