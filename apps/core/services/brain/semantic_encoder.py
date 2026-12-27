"""Lightweight semantic encoder for Tiny Brain memory & Stage-1 retrieval.

বাংলা মন্তব্য: `sentence-transformers/all-MiniLM-L6-v2` (22.7M params, Apache-2.0,
384-dim) ব্যবহার করে Tiny Brain-এর experience recall-এ semantic similarity যোগ করে।
512MB container ও offline CI সুরক্ষিত রাখতে:
- Default OFF (`SUPREMEAI_BRAIN_MINILM_ENABLED=true` হলে চালু)।
- Lazy optional backend (`fastembed` ONNX ~23MB অগ্রাধিকার, নইলে `sentence_transformers`);
  কোনোটি ইনস্টল না থাকলে বা ব্যর্থ হলে নীরবে `None` ফেরত দিয়ে lexical Jaccard-এ fallback করে।
"""
from __future__ import annotations

import importlib
import math
import os
from collections.abc import Callable, Sequence
from typing import Any

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIM = 384
FEATURE_FLAG = "SUPREMEAI_BRAIN_MINILM_ENABLED"

_BACKEND: Callable[[str], list[float]] | None = None
_BACKEND_INITIALIZED = False


def is_enabled() -> bool:
    """Return True when MiniLM semantic encoding is explicitly enabled."""
    return os.environ.get(FEATURE_FLAG, "").strip().lower() in {"1", "true", "yes"}


def _l2_normalize(vec: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(float(v) * float(v) for v in vec))
    if norm <= 0.0:
        return [0.0 for _ in vec]
    return [round(float(v) / norm, 6) for v in vec]


def _load_backend(model_id: str = MODEL_ID) -> Callable[[str], list[float]] | None:
    """Try fastembed (ONNX INT8, no PyTorch) first, then sentence_transformers."""
    for pkg in ("fastembed", "sentence_transformers"):
        try:
            mod = importlib.import_module(pkg)
        except Exception:
            continue
        if pkg == "fastembed" and hasattr(mod, "TextEmbedding"):
            embedder = mod.TextEmbedding(model_name=model_id)

            def _encode_fastembed(text: str, _emb: Any = embedder) -> list[float]:
                raw = next(iter(_emb.embed([text])))
                return _l2_normalize(raw.tolist() if hasattr(raw, "tolist") else raw)

            return _encode_fastembed
        if pkg == "sentence_transformers" and hasattr(mod, "SentenceTransformer"):
            st_model = mod.SentenceTransformer(model_id)

            def _encode_st(text: str, _m: Any = st_model) -> list[float]:
                raw = _m.encode(text, normalize_embeddings=True)
                return _l2_normalize(raw.tolist() if hasattr(raw, "tolist") else raw)

            return _encode_st
    return None


def reset_backend_for_tests() -> None:
    """Reset cached backend loader (unit tests only)."""
    global _BACKEND, _BACKEND_INITIALIZED
    _BACKEND = None
    _BACKEND_INITIALIZED = False


def encode(
    text: str,
    *,
    encoder: Callable[[str], Sequence[float]] | None = None,
) -> list[float] | None:
    """Encode text into a normalized 384-dim vector, or None when disabled/unavailable."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return None
    if encoder is not None:
        return _l2_normalize(encoder(cleaned))
    if not is_enabled():
        return None
    global _BACKEND, _BACKEND_INITIALIZED
    if not _BACKEND_INITIALIZED:
        _BACKEND = _load_backend(MODEL_ID)
        _BACKEND_INITIALIZED = True
    if _BACKEND is None:
        return None
    try:
        return _BACKEND(cleaned)
    except Exception:
        return None


def cosine_similarity(left: Sequence[float] | None, right: Sequence[float] | None) -> float:
    """Pure-Python cosine similarity clamped to [0.0, 1.0] for retrieval blending."""
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(float(a) * float(b) for a, b in zip(left, right, strict=True))
    norm_l = math.sqrt(sum(float(a) * float(a) for a in left))
    norm_r = math.sqrt(sum(float(b) * float(b) for b in right))
    if norm_l <= 0.0 or norm_r <= 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_l * norm_r)))


def hybrid_similarity(
    lexical_score: float,
    vec_left: Sequence[float] | None,
    vec_right: Sequence[float] | None,
    *,
    semantic_weight: float = 0.6,
) -> float:
    """Blend lexical Jaccard with MiniLM cosine similarity; falls back to lexical when absent."""
    lex = max(0.0, min(1.0, float(lexical_score)))
    if not vec_left or not vec_right or len(vec_left) != len(vec_right):
        return lex
    w = max(0.0, min(1.0, float(semantic_weight)))
    sem = cosine_similarity(vec_left, vec_right)
    return round((1.0 - w) * lex + w * sem, 6)
