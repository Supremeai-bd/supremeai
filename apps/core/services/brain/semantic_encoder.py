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
import logging
import math
import os
from collections.abc import Callable, Sequence
from typing import Any

logger = logging.getLogger(__name__)

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_ENV = "SUPREMEAI_BRAIN_MINILM_MODEL"
RERANKER_MODEL_ID = "cross-encoder/ms-marco-MiniLM-L6-v2"
EMBEDDING_DIM = 384
FEATURE_FLAG = "SUPREMEAI_BRAIN_MINILM_ENABLED"

_BACKEND: Callable[[str], list[float]] | None = None
_BACKEND_INITIALIZED = False
_RERANKER: Callable[[str, Sequence[str]], list[float]] | None = None
_RERANKER_INITIALIZED = False


def configured_model_id() -> str:
    """Return configured HF model id (e.g. njelitltd/tiny-brain-minilm) or default MiniLM."""
    return (os.environ.get(MODEL_ENV) or "").strip() or MODEL_ID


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
            logger.debug("Optional semantic encoder backend %s unavailable", pkg, exc_info=True)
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


def _sigmoid(score: float) -> float:
    clamped = max(-20.0, min(20.0, float(score)))
    return 1.0 / (1.0 + math.exp(-clamped))


def _load_reranker(model_id: str = RERANKER_MODEL_ID) -> Callable[[str, Sequence[str]], list[float]] | None:
    """Try fastembed TextCrossEncoder (ONNX ~23MB) first, then sentence_transformers CrossEncoder."""
    try:
        fe_ce = importlib.import_module("fastembed.rerank.cross_encoder")
        if hasattr(fe_ce, "TextCrossEncoder"):
            ce = fe_ce.TextCrossEncoder(model_name=model_id)

            def _score_fe(query: str, docs: Sequence[str], _ce: Any = ce) -> list[float]:
                return [_sigmoid(s) for s in _ce.rerank(query, list(docs))]

            return _score_fe
    except Exception:
        logger.debug("Optional fastembed cross-encoder unavailable", exc_info=True)
    try:
        st_mod = importlib.import_module("sentence_transformers")
        if hasattr(st_mod, "CrossEncoder"):
            ce = st_mod.CrossEncoder(model_id)

            def _score_st(query: str, docs: Sequence[str], _ce: Any = ce) -> list[float]:
                pairs = [(query, d) for d in docs]
                raw = _ce.predict(pairs)
                return [_sigmoid(s) for s in (raw.tolist() if hasattr(raw, "tolist") else raw)]

            return _score_st
    except Exception:
        logger.debug("Optional sentence_transformers cross-encoder unavailable", exc_info=True)
    return None


def reset_backend_for_tests() -> None:
    """Reset cached backend loaders (unit tests only)."""
    global _BACKEND, _BACKEND_INITIALIZED, _RERANKER, _RERANKER_INITIALIZED
    _BACKEND = None
    _BACKEND_INITIALIZED = False
    _RERANKER = None
    _RERANKER_INITIALIZED = False


def apply_model_prefix(text: str, kind: str = "passage") -> str:
    """multilingual-e5 পরিবারের জন্য আবশ্যক query/passage prefix (plan 2.2)।

    e5 মডেলগুলো prefix ছাড়া semantically দুর্বল হয়; অন্য মডেলে prefix নেই।
    """
    if "e5" in configured_model_id().lower():
        return f"{'query' if kind == 'query' else 'passage'}: {text}"
    return text


def encode(
    text: str,
    *,
    encoder: Callable[[str], Sequence[float]] | None = None,
    kind: str = "passage",
) -> list[float] | None:
    """Encode text into a normalized 384-dim vector, or None when disabled/unavailable."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return None
    prepared = apply_model_prefix(cleaned, kind)
    if encoder is not None:
        return _l2_normalize(encoder(prepared))
    if not is_enabled():
        return None
    global _BACKEND, _BACKEND_INITIALIZED
    if not _BACKEND_INITIALIZED:
        _BACKEND = _load_backend(configured_model_id())
        _BACKEND_INITIALIZED = True
    if _BACKEND is None:
        return None
    try:
        return _BACKEND(prepared)
    except Exception:
        logger.debug("Semantic encoder inference failed; falling back to lexical", exc_info=True)
        return None


def encode_batch(
    texts: Sequence[str],
    *,
    encoder: Callable[[str], Sequence[float]] | None = None,
    kind: str = "passage",
) -> list[list[float]] | None:
    """Batch encode — সবগুলো সফল হলেই তালিকা, নইলে None (all-or-nothing)।"""
    vectors: list[list[float]] = []
    for text in texts:
        vec = encode(text, encoder=encoder, kind=kind)
        if vec is None:
            return None
        vectors.append(vec)
    return vectors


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


def rerank_scores(
    query: str,
    documents: Sequence[str],
    *,
    scorer: Callable[[str, Sequence[str]], Sequence[float]] | None = None,
) -> list[float] | None:
    """Score (query, doc) pairs with ms-marco-MiniLM-L6-v2, or None when disabled/unavailable."""
    cleaned_q = " ".join((query or "").split())
    if not cleaned_q or not documents:
        return None
    if scorer is not None:
        return [max(0.0, min(1.0, float(s))) for s in scorer(cleaned_q, documents)]
    if not is_enabled():
        return None
    global _RERANKER, _RERANKER_INITIALIZED
    if not _RERANKER_INITIALIZED:
        _RERANKER = _load_reranker(RERANKER_MODEL_ID)
        _RERANKER_INITIALIZED = True
    if _RERANKER is None:
        return None
    try:
        return [max(0.0, min(1.0, float(s))) for s in _RERANKER(cleaned_q, documents)]
    except Exception:
        logger.debug("Semantic reranker inference failed; preserving original order", exc_info=True)
        return None


def rerank_candidates(
    query: str,
    candidates: Sequence[dict[str, Any]],
    *,
    text_fn: Callable[[dict[str, Any]], str],
    top_k: int = 10,
    scorer: Callable[[str, Sequence[str]], Sequence[float]] | None = None,
) -> list[dict[str, Any]]:
    """Rerank up to top_k candidates using MiniLM CrossEncoder; preserves order when disabled."""
    items = list(candidates)
    if len(items) <= 1:
        return items
    head = items[: max(1, top_k)]
    tail = items[max(1, top_k) :]
    scores = rerank_scores(query, [text_fn(item) for item in head], scorer=scorer)
    if not scores or len(scores) != len(head):
        return items
    ranked = [
        {**item, "rerank_score": round(score, 4)}
        for score, item in sorted(zip(scores, head, strict=True), key=lambda pair: pair[0], reverse=True)
    ]
    return ranked + tail
