"""gateway/service/embeddings.py — OpenAI-compatible embeddings engine (local-first).

বাংলা: top-tier provider parity-র বড় গ্যাপ ছিল পাবলিক `/v1/embeddings`।
core/embeddings.py (SSOT, 384-dim pgvector) আগে থেকেই একই ডকট্রিনে কাজ করে —
এখানে সেই ডকট্রিন গেটওয়ে এজে ইউজার-ফেসিং এন্ডপয়েন্টে:

- Provider chain (core/embeddings.py ধরনেই, স্পষ্ট DEGRADED ঘোষণা সহ):
  1. semantic provider (opt-in): Gemini `text-embedding-004` — আসল সেমান্টিক
     এমবেডিং; `SUPREMEAI_EMBEDDINGS_PROVIDER=gemini` + key ছাড়া চালু হয় না।
     অথবা brain provider (plan 2.2): `SUPREMEAI_EMBEDDINGS_PROVIDER=brain` —
     core brain service-এর `/v1/brain/embed` (fastembed INT8, e5-small
     configure করা যায়)।
  2. local deterministic fallback: hashed bag-of-words (stopword-filtered,
     sublinear TF, multi-probe signed hashing) → 384-dim L2-normalized।
     সম্পূর্ণ offline, শূন্য-খরচ, পুনরুৎপাদনযোগ্য।

Wire honesty (গেটওয়ে মতবাদ): রেসপন্সের `model` ফিল্ডে সর্বদা যে ইঞ্জিন সত্যিই
সামলালো তারই নাম থাকে — বানানো সাফল্য বা silent provider-switch কখনো নয়।
প্রদানকারী ব্যর্থ হলে 502 (স্পেস-মিক্সিং রোধে স্বয়ংক্রিয় fallback নয়: একই
ইনডেক্সে দুই ধরনের vector space তুলনাযোগ্য নয়)।
"""
from __future__ import annotations

import base64
import hashlib
import math
import os
import re
import struct
from dataclasses import dataclass, field

from gateway.service.openai_input import normalize_text_inputs
from gateway.service.pool import configured_provider_key, primary_key_env

LOCAL_MODEL = "supremeai-embed-local-384"
GEMINI_DEFAULT_MODEL = "text-embedding-004"
EMBED_DIM = 384

def _env_positive_int(name: str, default: int) -> int:
    # বাংলা (Dynamic Audit #15): env override, অবৈধ হলে ডিফল্ট (fail-safe)।
    try:
        value = int(os.environ.get(name, ""))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


MAX_INPUTS_PER_REQUEST = _env_positive_int("EMBED_MAX_INPUTS_PER_REQUEST", 2048)
MAX_CHARS_PER_INPUT = _env_positive_int("EMBED_MAX_CHARS_PER_INPUT", 8192)

# core/embeddings.py fallback-এর সাথে সামঞ্জস্য: ছোট ইংরেজি stopword সেট
# (বাংলা টোকেনের জন্য কোনো stopword ফিল্টার নেই — টোকেনাইজেশন ইউনিকোড-সচেতন)।
_STOPWORDS = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from", "has", "have", "if", "in", "into", "is", "it", "its", "of", "on", "or", "such", "that", "the", "their", "then", "there", "these", "they", "this", "to", "was", "were", "will", "with"]
)

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


class EmbeddingProviderError(RuntimeError):
    """semantic provider সত্যিই ব্যর্থ — silent fallback নয়, সৎ 502।"""

    # বাংলা মন্তব্য: CWE-209 হার্ডেনিং (issue #1840) — response-body-তে কেবল এই ফিক্সড
    # client_message যাবে; আসল upstream কারণ (f"semantic embedding call failed: {exc}")
    # শুধু লগে যাবে।
    client_message = "Semantic embedding provider is temporarily unavailable"


@dataclass(frozen=True)
class EmbeddingOutcome:
    vectors: list[list[float]]
    model: str  # যে ইঞ্জিন সত্যিই সামলালো (wire honesty)
    prompt_tokens: int
    provider: str  # "local" | "gemini" | "brain"
    degraded: bool = False  # local fallback = DEGRADED, ঘোষিত
    warnings: list[str] = field(default_factory=list)


def estimate_tokens(text: str) -> int:
    """সস্তা, সুস্পষ্ট টোকেন অনুমান (billing usage — মডেল tokenizer ছাড়া)।"""
    return max(1, len(_TOKEN_RE.findall(text or "")))


def _local_vector(text: str) -> list[float]:
    """hashed bag-of-words → 384-dim; deterministic (md5, কোনো RNG নেই)।"""
    vec = [0.0] * EMBED_DIM
    counts: dict[str, int] = {}
    for token in _TOKEN_RE.findall((text or "").lower()):
        if token in _STOPWORDS or len(token) < 2:
            continue
        counts[token] = counts.get(token, 0) + 1
    for token, count in counts.items():
        weight = 1.0 + math.log(count)  # sublinear TF
        digest = hashlib.md5(token.encode("utf-8"), usedforsecurity=False).digest()
        # multi-probe signed hashing: ৩টি probe index, একটি sign bit।
        for probe in range(3):
            off = probe * 4
            idx = int.from_bytes(digest[off : off + 4], "big") % EMBED_DIM
            sign = 1.0 if digest[12 + probe] & 1 else -1.0
            vec[idx] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def _validate_inputs(inputs: object) -> list[str]:
    """OpenAI semantics: input = string বা string[] — অন্য কিছু 400-এর যোগ্য।

    টাইপ-নরমালাইজেশন `gateway.service.openai_input`-এর একক সূত্র (DRY —
    moderation endpoint-ও এটিই ব্যবহার করে)।
    """
    texts = normalize_text_inputs(inputs)
    if len(texts) > MAX_INPUTS_PER_REQUEST:
        raise ValueError(f"too many inputs (max {MAX_INPUTS_PER_REQUEST})")
    for text in texts:
        if len(text) > MAX_CHARS_PER_INPUT:
            raise ValueError(f"input exceeds {MAX_CHARS_PER_INPUT} characters")
        if not text.strip():
            raise ValueError("input items must be non-empty strings")
    return texts


def _brain_embed_url() -> str:
    """Brain embed endpoint URL (plan 2.2): explicit URL wins, else core origin."""
    explicit = (os.getenv("SUPREMEAI_BRAIN_EMBED_URL") or "").strip()
    if explicit:
        return explicit.rstrip("/")
    core_url = (os.getenv("SUPREMEAI_CORE_URL") or "").strip().rstrip("/")
    return f"{core_url}/v1/brain/embed" if core_url else ""


async def _brain_embed(texts: list[str], kind: str = "passage") -> tuple[list[list[float]], str]:
    """Brain-service embeddings (fastembed INT8) — failure = EmbeddingProviderError.

    Wire honesty: returned model is whatever the brain service actually
    served; no mixing with the hashed-local vector space on failure.
    """
    import httpx  # lazy: local path চাইলে httpx ছাড়াই চলে

    url = _brain_embed_url()
    if not url:
        raise EmbeddingProviderError(
            "brain embeddings provider requested but "
            "SUPREMEAI_BRAIN_EMBED_URL/SUPREMEAI_CORE_URL is not configured"
        )
    headers = {"Content-Type": "application/json"}
    internal_key = (
        os.getenv("SUPREMEAI_BRAIN_EMBED_KEY") or os.getenv("INTERNAL_API_KEY") or ""
    ).strip()
    if internal_key:
        headers["X-Internal-Api-Key"] = internal_key
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            response = await client.post(url, json={"texts": texts, "kind": kind}, headers=headers)
            if response.status_code != 200:
                raise EmbeddingProviderError(
                    f"brain embedding service returned status {response.status_code}"
                )
            data = response.json()
    except EmbeddingProviderError:
        raise
    except Exception as exc:
        raise EmbeddingProviderError(f"brain embedding call failed: {exc}") from exc
    try:
        rows = data["embeddings"]
        vectors = [list(map(float, row)) for row in rows]
        served_model = str(data.get("model") or "brain")
    except (KeyError, TypeError, ValueError) as exc:
        raise EmbeddingProviderError("brain embedding service returned a malformed payload") from exc
    if len(vectors) != len(texts) or any(not v for v in vectors):
        raise EmbeddingProviderError("brain embedding service returned a wrong batch size")
    return vectors, served_model


def _resolve_provider(model: str | None) -> tuple[str, str]:
    """(provider, model_name) — caller-এর model বা env default থেকে।

    বাংলা: `SUPREMEAI_EMBEDDINGS_PROVIDER` = "local" (ডিফল্ট) | "gemini" | "brain" (plan 2.2)।
    semantic provider স্পষ্ট opt-in; নাহলে সর্বদা local (শূন্য-খরচ, offline)।
    """
    requested = (model or "").strip()
    env_provider = os.getenv("SUPREMEAI_EMBEDDINGS_PROVIDER", "local").strip().lower()
    if requested.lower() in ("", LOCAL_MODEL, "local", "supremeai-embed"):
        if env_provider == "brain":
            return "brain", requested or "brain"
        return ("gemini" if env_provider == "gemini" else "local"), (
            GEMINI_DEFAULT_MODEL if env_provider == "gemini" else LOCAL_MODEL
        )
    # caller স্পষ্ট semantic মডেল চেয়েছে।
    if "embed" in requested.lower() or "e5" in requested.lower() or "minilm" in requested.lower():
        if env_provider == "brain":
            return "brain", requested
        if env_provider != "gemini":
            err = ValueError(
                f"model '{requested}' requires the semantic embeddings provider; "
                f"set SUPREMEAI_EMBEDDINGS_PROVIDER=gemini and {primary_key_env('gemini')} "
                f"(or =brain for the brain-service embedder)"
            )
            # বাংলা মন্তব্য: echo কেবল caller-এর নিজের model নাম (stack-trace/internal লিক নয়);
            # explicit client_message contract — handler এটিই body-তে পাঠাবে (issue #1840)।
            err.client_message = err.args[0]
            raise err
        return "gemini", requested
    # অচেনা মডেল-নাম: বানানো সাফল্য নয় — স্পষ্ট অস্বীকৃতি।
    err = ValueError(
        f"unknown embeddings model '{requested}'; served models: "
        f"'{LOCAL_MODEL}' (local) or semantic models via "
        f"SUPREMEAI_EMBEDDINGS_PROVIDER=gemini|brain"
    )
    err.client_message = err.args[0]
    raise err


async def _gemini_embed(texts: list[str], model: str) -> list[list[float]]:
    """Gemini batchEmbedContents — ব্যর্থ হলে EmbeddingProviderError (fallback নেই)।"""
    import httpx  # lazy: local path চাইলে httpx ছাড়াই চলে

    api_key = configured_provider_key("gemini")
    if not api_key:
        raise EmbeddingProviderError(
            f"semantic embeddings requested but {primary_key_env('gemini')} is not configured"
        )
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:batchEmbedContents"
    )
    payload = {
        "requests": [
            {"model": f"models/{model}", "content": {"parts": [{"text": text}]}}
            for text in texts
        ]
    }
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            response = await client.post(url, params={"key": api_key}, json=payload)
            response.raise_for_status()
            data = response.json()
    except Exception as exc:
        raise EmbeddingProviderError(f"semantic embedding call failed: {exc}") from exc
    try:
        rows = data["embeddings"]
        vectors = [list(map(float, row["values"])) for row in rows]
    except (KeyError, TypeError, ValueError) as exc:
        raise EmbeddingProviderError("semantic provider returned a malformed payload") from exc
    if len(vectors) != len(texts):
        raise EmbeddingProviderError("semantic provider returned a wrong batch size")
    return vectors


async def embed_texts(
    inputs: object,
    model: str | None = None,
    *,
    encoding_format: str = "float",
) -> EmbeddingOutcome:
    """texts → vectors। ValueError = caller error (400), EmbeddingProviderError = 502।"""
    texts = _validate_inputs(inputs)
    if encoding_format not in ("float", "base64"):
        raise ValueError("encoding_format must be 'float' or 'base64'")

    provider, resolved_model = _resolve_provider(model)
    prompt_tokens = sum(estimate_tokens(t) for t in texts)

    if provider == "gemini":
        # স্পেস-মিক্সিং রোধে silent fallback নেই (core/embeddings.py সতর্কতাও
        # একই: দুই provider-এর vector space তুলনাযোগ্য নয়) — ব্যর্থতা সরাসরি উপরে।
        vectors = await _gemini_embed(texts, resolved_model)
        return EmbeddingOutcome(
            vectors=vectors,
            model=resolved_model,
            prompt_tokens=prompt_tokens,
            provider="gemini",
        )

    if provider == "brain":
        # Plan 2.2: brain-service semantic embeddings; served model from wire.
        vectors, served_model = await _brain_embed(texts)
        return EmbeddingOutcome(
            vectors=vectors,
            model=served_model,
            prompt_tokens=prompt_tokens,
            provider="brain",
        )

    vectors = [_local_vector(t) for t in texts]
    return EmbeddingOutcome(
        vectors=vectors,
        model=LOCAL_MODEL if resolved_model == "local" else resolved_model,
        prompt_tokens=prompt_tokens,
        provider="local",
        degraded=resolved_model == LOCAL_MODEL,
    )


def encode_vector_base64(vector: list[float]) -> str:
    """OpenAI base64 encoding: little-endian float32 array → base64।"""
    return base64.b64encode(struct.pack(f"<{len(vector)}f", *vector)).decode("ascii")


def build_response(outcome: EmbeddingOutcome, encoding_format: str = "float") -> dict:
    """OpenAI `/v1/embeddings` response body."""
    data = []
    for index, vector in enumerate(outcome.vectors):
        item = {"object": "embedding", "index": index}
        if encoding_format == "base64":
            item["embedding"] = encode_vector_base64(vector)
        else:
            item["embedding"] = vector
        data.append(item)
    response = {
        "object": "list",
        "data": data,
        "model": outcome.model,  # যে ইঞ্জিন সত্যিই সামলালো
        "usage": {
            "prompt_tokens": outcome.prompt_tokens,
            "total_tokens": outcome.prompt_tokens,
        },
    }
    if outcome.provider == "local":
        response["supremeai"] = {
            "engine": "local-hash",
            "dimensions": EMBED_DIM,
            "degraded": outcome.degraded,
        }
    elif outcome.provider == "brain":
        response["supremeai"] = {
            "engine": "brain",
            "dimensions": len(outcome.vectors[0]) if outcome.vectors else EMBED_DIM,
            "degraded": False,
        }
    return response


__all__ = [
    "EMBED_DIM",
    "LOCAL_MODEL",
    "EmbeddingOutcome",
    "EmbeddingProviderError",
    "build_response",
    "embed_texts",
    "encode_vector_base64",
    "estimate_tokens",
]
