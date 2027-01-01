"""Semantic, experience-aware planner for the isolated Tiny Brain service.

This module deliberately contains no intent keyword dictionaries. Meaning is
supplied by three dynamic sources instead:

1. a trusted Gateway/frontend semantic hint (``SemanticIntentHint``),
2. the caller-filtered capability catalog metadata in the request, and
3. tenant-scoped verified experience recalled by ``experience_store``.

Capability relevance is computed from token + character n-gram similarity over
the supplied catalog text. That makes ranking sensitive to morphology and
spelling variation without pretending that lexical similarity is a language
model. Low similarity produces an explicit abstention rather than a guessed
intent. Capability risk declared in the catalog is safety metadata, not a
keyword rule, and can only raise the confirmation boundary.

The output is advisory only. Gateway/MCP policy still owns authorization,
approval, provider selection and execution.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

try:
    from .brain_capability_contract import DiscoveredCapability
except ImportError:  # Isolated Docker runtime imports this module top-level.
    from brain_capability_contract import DiscoveredCapability
try:
    from .router import is_destructive_task
except ImportError:  # Isolated Docker runtime imports this module top-level.
    from router import is_destructive_task

SEMANTIC_PLANNER_VERSION = "semantic-experience-v1"

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_BENGALI_RE = re.compile(r"[\u0980-\u09FF]")
_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_.-]{0,63}$")
_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

_MAX_SCORED_CHARS = 6_000
_MIN_CANDIDATE_SCORE = 0.02
_ABSTAIN_CONFIDENCE = 0.35


class SemanticIntentHint(BaseModel):
    """Bounded semantic decision supplied by a trusted Gateway/analyzer.

    The hint may *raise* risk or complexity. It can never lower a boundary
    imposed by catalog risk metadata.
    """

    model_config = ConfigDict(extra="forbid")

    goal: str | None = Field(
        None,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9:_.-]{0,63}$",
        description="Analyzer/Gateway goal identifier, e.g. generate_image or ai_lab.animate_image",
    )

    language: Literal["bn", "bn-Latn", "en"] | None = None
    confidence: float | None = Field(None, ge=0.0, le=1.0)
    needs_web: bool | None = None
    freshness: Literal["none", "recent", "real_time"] | None = None
    complexity: Literal["simple", "medium", "complex"] | None = None
    security_boundary: Literal["none", "sensitive", "destructive"] | None = None
    requires_confirmation: bool | None = None
    preferred_capabilities: list[str] = Field(
        default_factory=list,
        max_length=12,
        description="Capability names preferred by the trusted semantic analyzer",
    )


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").casefold().split())[:_MAX_SCORED_CHARS]


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(_normalize(text))


def _ngrams(text: str, sizes: tuple[int, ...] = (3, 4, 5)) -> list[str]:
    normalized = _normalize(f" {text or ''} ")
    grams: list[str] = []
    for size in sizes:
        if len(normalized) >= size:
            grams.extend(normalized[index : index + size] for index in range(len(normalized) - size + 1))
    return grams


def _feature_counts(text: str, *, weight: float = 1.0) -> Counter[str]:
    counts: Counter[str] = Counter()
    for token in _tokens(text):
        counts[f"t:{token}"] += weight
    for gram in _ngrams(text):
        counts[f"n:{gram}"] += weight * 0.35
    return counts


def _split_identifier(text: str) -> str:
    spaced = _CAMEL_BOUNDARY_RE.sub(" ", text or "")
    return spaced.replace("_", " ").replace("-", " ").replace(":", " ")


def _capability_feature_counts(capability: DiscoveredCapability) -> Counter[str]:
    counts: Counter[str] = Counter()
    counts.update(_feature_counts(capability.name, weight=3.0))
    counts.update(_feature_counts(_split_identifier(capability.name), weight=2.0))
    counts.update(_feature_counts(capability.domain, weight=2.0))
    counts.update(_feature_counts(_split_identifier(capability.domain), weight=1.5))
    counts.update(_feature_counts(capability.summary, weight=2.0))
    counts.update(_feature_counts(capability.description, weight=1.0))
    for field_name, field in [*capability.parameters.items(), *capability.outputs.items()]:
        counts.update(_feature_counts(field_name, weight=1.5))
        counts.update(_feature_counts(_split_identifier(field_name), weight=1.0))
        if field.description:
            counts.update(_feature_counts(field.description, weight=1.0))
    return counts


def _idf(documents: list[Counter[str]]) -> dict[str, float]:
    doc_freq: Counter[str] = Counter()
    for document in documents:
        doc_freq.update(document.keys())
    total = max(1, len(documents))
    return {
        feature: math.log((total + 1.0) / (frequency + 1.0)) + 1.0
        for feature, frequency in doc_freq.items()
    }


def _vector(counts: Counter[str], idf: dict[str, float]) -> dict[str, float]:
    vector: dict[str, float] = {}
    for feature, count in counts.items():
        if count <= 0:
            continue
        vector[feature] = (1.0 + math.log(count)) * idf.get(feature, 1.0)
    return vector


def _cosine(left: dict[str, float], right: dict[str, float]) -> float:
    if not left or not right:
        return 0.0
    common = left.keys() & right.keys()
    if not common:
        return 0.0
    numerator = sum(left[feature] * right[feature] for feature in common)
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    if left_norm <= 0 or right_norm <= 0:
        return 0.0
    return max(0.0, min(1.0, numerator / (left_norm * right_norm)))


try:
    # বাংলা (#3244): flat `core.` নেমস্পেস আগে — ডকার-ইমেজে `apps` প্যাকেজ নেই।
    from core.services.brain.router import _bounded_budget, _complexity_rank
except ImportError:
    from router import _bounded_budget, _complexity_rank  # type: ignore[no-redef]


def _safe_strategy(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    key = str(raw.get("key") or "").strip()
    steps = raw.get("steps") if isinstance(raw.get("steps"), list) else []
    safe_steps = [
        str(step).strip()
        for step in steps[:8]
        if _IDENTIFIER_RE.fullmatch(str(step).strip())
    ]
    if not _IDENTIFIER_RE.fullmatch(key):
        return None
    return {"key": key, "steps": safe_steps}


def _experience_signals(
    learning_guidance: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, float, set[str]]:
    if not isinstance(learning_guidance, dict):
        return None, 0.0, set()
    recommended = learning_guidance.get("recommended_strategy")
    strategy: dict[str, Any] | None = None
    similarity = 0.0
    if isinstance(recommended, dict):
        strategy = _safe_strategy(recommended.get("strategy"))
        try:
            similarity = max(0.0, min(1.0, float(recommended.get("similarity") or 0.0)))
        except (TypeError, ValueError):
            similarity = 0.0

    avoided: set[str] = set()
    for item in learning_guidance.get("avoid_strategies") or []:
        if not isinstance(item, dict):
            continue
        avoided_strategy = _safe_strategy(item.get("strategy"))
        if avoided_strategy:
            avoided.add(avoided_strategy["key"])
            avoided.update(avoided_strategy["steps"])
    return strategy, similarity, avoided


def build_semantic_plan(
    task: str,
    *,
    capabilities: list[DiscoveredCapability] | None = None,
    semantic_intent: SemanticIntentHint | dict[str, Any] | None = None,
    learning_guidance: dict[str, Any] | None = None,
    complexity_hint: str | None = None,
    context_length: int | None = None,
    preferred_provider: str | None = None,
    goal_context_count: int = 0,
    clarification_provided: bool = False,
) -> dict[str, Any]:
    """Build an advisory semantic plan without intent wordlists.

    The query combines the raw task with the trusted analyzer goal text. The
    candidate corpus is only the caller-supplied catalog in this request, so
    ranking improves as the catalog and verified experience grow; no prompt
    vocabulary is baked into this module.
    """

    hint = semantic_intent
    if isinstance(hint, dict):
        try:
            hint = SemanticIntentHint.model_validate(hint)
        except Exception:
            hint = None

    catalog = list(capabilities or [])
    recommended_strategy, experience_similarity, avoided = _experience_signals(learning_guidance)

    query_text = _normalize(task)
    if hint is not None and hint.goal:
        query_text = _normalize(f"{query_text} {_split_identifier(hint.goal)} {_split_identifier(hint.goal)}")
    query_counts = _feature_counts(query_text)
    capability_counts = [_capability_feature_counts(capability) for capability in catalog]
    idf = _idf([query_counts, *capability_counts])
    query_vector = _vector(query_counts, idf)

    preferred = set(hint.preferred_capabilities) if hint is not None else set()
    recommended_steps = set(recommended_strategy["steps"]) if recommended_strategy else set()
    scored: list[dict[str, Any]] = []
    for capability, counts in zip(catalog, capability_counts):
        score = _cosine(query_vector, _vector(counts, idf))
        if capability.name in preferred:
            score = min(1.0, score + 0.15)
        if capability.name in recommended_steps:
            score = min(1.0, score + 0.20 * experience_similarity)
        if capability.name in avoided:
            score = max(0.0, score - 0.20)
        scored.append(
            {
                "name": capability.name,
                "domain": capability.domain,
                "risk": capability.risk,
                "score": round(score, 4),
            }
        )
    scored.sort(key=lambda item: (-float(item["score"]), str(item["name"])))

    positive = [item for item in scored if float(item["score"]) > _MIN_CANDIDATE_SCORE]
    selected = positive[:3]
    top = selected[0] if selected else None
    top_capability = next((cap for cap in catalog if top and cap.name == top["name"]), None)
    margin = 0.0
    if len(positive) >= 2:
        margin = max(0.0, float(positive[0]["score"]) - float(positive[1]["score"]))
    elif positive:
        margin = float(positive[0]["score"])

    reasons: list[str] = []
    if hint is not None and (hint.goal or hint.preferred_capabilities or hint.confidence is not None):
        reasons.append("trusted_semantic_hint")
    if top is not None:
        reasons.append("capability_text_match")
    if recommended_strategy is not None and experience_similarity >= 0.25:
        reasons.append("verified_experience_match")

    confidence = 0.0
    if top is not None:
        confidence = 0.70 * float(top["score"]) + 0.20 * margin + 0.10 * experience_similarity
    if hint is not None and hint.confidence is not None:
        confidence = 0.5 * confidence + 0.5 * float(hint.confidence) if top is not None else float(hint.confidence)
    if recommended_strategy is not None and experience_similarity >= 0.25:
        confidence = max(confidence, 0.35 + 0.45 * experience_similarity)
    confidence = round(max(0.0, min(1.0, confidence)), 4)

    abstain = top is None and hint is None and recommended_strategy is None
    if top is not None and confidence < _ABSTAIN_CONFIDENCE and (hint is None or hint.confidence is None):
        abstain = True
    if abstain:
        reasons.append("low_semantic_match_abstain")
        selected = []
        top = None
        top_capability = None

    if hint is not None and hint.language:
        language = hint.language
    elif _BENGALI_RE.search(query_text):
        language = "bn"
    else:
        language = "en"

    token_count = len(_tokens(task))
    if token_count < 20 and goal_context_count <= 1 and (context_length or 0) <= 4000:
        complexity = "simple"
    elif token_count < 80 and goal_context_count <= 3 and (context_length or 0) <= 8000:
        complexity = "medium"
    else:
        complexity = "complex"
    if clarification_provided and complexity == "simple":
        complexity = "medium"
    for candidate_complexity in (complexity_hint, hint.complexity if hint else None):
        if candidate_complexity:
            mapped = {"low": "simple", "medium": "medium", "high": "complex"}.get(candidate_complexity, candidate_complexity)
            if _complexity_rank(mapped) > _complexity_rank(complexity):
                complexity = mapped

    security_boundary = "none"
    if hint is not None and hint.security_boundary:
        security_boundary = hint.security_boundary
    if top_capability is not None and top_capability.risk == "destructive":
        security_boundary = "destructive"
    elif top_capability is not None and top_capability.risk == "write" and security_boundary == "none":
        security_boundary = "sensitive"
    # বাংলা (2027-01-01 live প্রমাণ): catalog না থাকলে semantic path নিজে কোনো
    # destructive বাক্য ধরত না ("delete all user records" → none)। শুধু *উঁচু*
    # করা যায় (কখনো নামানো নয়) — task text-এর যৌগিক নিয়ম router-এর সঙ্গে shared।
    if security_boundary != "destructive" and is_destructive_task(
            unicodedata.normalize("NFC", task or "").strip().lower()):
        security_boundary = "destructive"
        reasons.append("task_text_destructive")

    requires_confirmation = bool(hint.requires_confirmation) if hint is not None else False
    if security_boundary == "destructive" or (top_capability is not None and top_capability.risk in {"write", "destructive"}):
        requires_confirmation = True
        reasons.append("capability_risk_confirmation")

    if hint is not None and hint.goal:
        intent = hint.goal
    elif top_capability is not None:
        intent = top_capability.domain if _IDENTIFIER_RE.fullmatch(top_capability.domain) else top_capability.name
    elif recommended_strategy is not None:
        intent = recommended_strategy["key"]
    else:
        intent = "general"

    required_capabilities = [str(item["name"]) for item in selected]
    if requires_confirmation and "human_review" not in required_capabilities:
        required_capabilities.append("human_review")

    if recommended_strategy is not None:
        strategy = recommended_strategy
    else:
        # StrategyExperience keys allow [A-Za-z0-9:_-] only (RoutePlan schema);
        # dotted goals (ai_lab.animate_image) are flattened here.
        safe_intent = re.sub(r"[^A-Za-z0-9:_-]", "_", intent)
        strategy = {
            "key": f"semantic:{safe_intent}"[:64],
            "steps": required_capabilities[:3],
        }

    budget = _bounded_budget(complexity, context_length)
    if requires_confirmation or abstain:
        budget["max_tool_calls"] = 0

    return {
        "schema_version": 2,
        "classifier": SEMANTIC_PLANNER_VERSION,
        "classification_score": confidence,
        "language": language,
        "intent": intent,
        "needs_web": bool(hint.needs_web) if hint is not None and hint.needs_web is not None else False,
        "freshness": hint.freshness if hint is not None and hint.freshness else "none",
        "complexity": complexity,
        "security_boundary": security_boundary,
        "requires_confirmation": requires_confirmation,
        "provider_preference": (preferred_provider or "auto").strip().lower() or "auto",
        "required_capabilities": required_capabilities,
        "strategy": strategy,
        "candidates": scored[:5],
        "abstain": abstain,
        "reasons": reasons,
        "budget": budget,
        "advisory_only": True,
    }


def build_semantic_discovery(
    task: str,
    *,
    capabilities: list[DiscoveredCapability] | None,
    semantic_intent: SemanticIntentHint | dict[str, Any] | None,
    learning_guidance: dict[str, Any] | None,
    complexity_hint: str | None = None,
    context_length: int | None = None,
    preferred_provider: str | None = None,
    goal_context_count: int = 0,
    clarification_provided: bool = False,
) -> dict[str, Any]:
    """Return catalog matches from the same semantic scoring path."""

    plan = build_semantic_plan(
        task,
        capabilities=capabilities,
        semantic_intent=semantic_intent,
        learning_guidance=learning_guidance,
        complexity_hint=complexity_hint,
        context_length=context_length,
        preferred_provider=preferred_provider,
        goal_context_count=goal_context_count,
        clarification_provided=clarification_provided,
    )
    selected = {
        str(item["name"]): float(item["score"])
        for item in plan["candidates"]
        if float(item["score"]) > _MIN_CANDIDATE_SCORE and not plan["abstain"]
    }
    catalog = {capability.name: capability for capability in capabilities or []}
    matches = [
        {
            "capability_name": name,
            "domain": catalog[name].domain,
            "score": score,
            "risk": catalog[name].risk,
            "estimated_cost_units": 1.0,
        }
        for name, score in sorted(selected.items(), key=lambda item: (-item[1], item[0]))[:3]
    ]
    return {
        "discovery_version": "semantic-experience-v1",
        "query_fingerprint": None,
        "matches": matches,
        "normalized_domains": sorted({item["domain"] for item in matches}),
        "status": "matches_found" if matches else "no_relevant_match",
        "abstain": bool(matches) is False,
    }
