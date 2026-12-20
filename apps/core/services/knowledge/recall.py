"""core.services.knowledge — runtime READ path for the system's own knowledge (PR A).

বাংলা (owner 2026-11-29): production-এ ইউজারের এমন চাহিদা আসবে যা আমরা আগে
থেকে preset করতে পারি না — তখন বুদ্ধিমান কাজের একটি উৎস হলো **সিস্টেমের নিজের
জমা জ্ঞান**: প্রতিটি merged PR-এর validated decision record (ai_decision_candidates,
status=promoted) আর admin/promote-অনুমোদিত ai_verified_memories। CI প্রতিদিন
এগুলো লিখে — কিন্তু runtime কখনো পড়ত না। এই মডিউল সেই সত্য পাঠপথ:

* শুধুমাত্র **promoted/approved** জ্ঞান (fail-closed — pending/rejected নয়);
* relevance = লেক্সিক্যাল মিল (কোনো নতুন dependency/model call নেই);
* ক্লায়েন্ট নেই / টেবিল নেই / নেটওয়ার্ক ব্যর্থ → **সৎ খালি []** + লাউড warning —
  কখনো ভান করা "জ্ঞান" নয় (Rule: honesty over helpfulness)।
"""
from __future__ import annotations

import re
from typing import Any

from core.monitoring.logging_config import logger

_TOKEN_SPLIT = re.compile(r"[a-zA-Z০-৯\u0980-\u09FF]{2,}")

#: কোন কোন ফিল্ড থেকে relevance স্কোর হয় — ছোট টেবিল, full scan যথেষ্ট।
_CANDIDATES_TABLE = "ai_decision_candidates"
_VERIFIED_TABLE = "ai_verified_memories"
_FETCH_LIMIT = 50
_STOP_TOKENS = {
    "the", "and", "for", "with", "this", "that", "from", "into", "how", "what",
    "when", "our", "his", "her", "their", "have", "has", "had", "was", "were",
    "will", "would", "should", "could", "make", "made", "work", "works",
}


def _tokens(text: str) -> set[str]:
    return {t.casefold() for t in _TOKEN_SPLIT.findall(text or "") if t.casefold() not in _STOP_TOKENS}


def _get_client() -> Any:
    """Cached service-role Supabase client — None হলে সৎ অজানা (কোনো ভান নয়)।"""
    global _client_cache
    try:
        return _client_cache
    except NameError:
        pass
    client = None
    try:
        import os

        from supabase import create_client

        from core.config import settings

        url = settings.supabase_url
        key = (
            os.getenv("SUPABASE_SERVICE_ROLE_KEY")
            or os.getenv("SUPABASE_KEY")
            or os.getenv("SUPABASE_ANON_KEY")
        )
        if url and key:
            client = create_client(url, key)
    except Exception as exc:
        logger.warning(f"[knowledge-recall] supabase unavailable — recall degrades honestly: {exc}")
        client = None
    _client_cache = client
    return client


def reset_client_cache() -> None:
    """টেস্ট-সিম (production কখনো ডাকে না)।"""
    global _client_cache
    _client_cache = None


def _flatten_pattern(pattern: Any) -> dict[str, Any]:
    """reasoning_pattern jsonb → সরল dict (অনুপস্থিত ফিল্ড সৎ খালি)।"""
    if not isinstance(pattern, dict):
        return {}
    return {
        "task_family": str(pattern.get("task_family") or ""),
        "approach": str(pattern.get("approach") or ""),
        "steps": [str(s) for s in (pattern.get("steps") or []) if str(s).strip()][:4],
        "stop_conditions": [str(s) for s in (pattern.get("stop_conditions") or []) if str(s).strip()][:4],
        "alternatives_rejected": [str(s) for s in (pattern.get("alternatives_rejected") or []) if str(s).strip()][:3],
    }


def _rows_to_insights(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows or []:
        pattern = _flatten_pattern(row.get("reasoning_pattern"))
        if not pattern.get("approach") and not pattern.get("steps"):
            continue
        out.append(
            {
                "candidate_id": row.get("candidate_id") or row.get("id"),
                "source_number": row.get("source_number"),
                "task_family": pattern.get("task_family") or str(row.get("task_family") or row.get("decision") or ""),
                "decision": str(row.get("decision") or ""),
                "approach": pattern.get("approach"),
                "steps": pattern.get("steps"),
                "stop_conditions": pattern.get("stop_conditions"),
                "alternatives_rejected": pattern.get("alternatives_rejected"),
                "promoted_by": str(row.get("promoted_by") or row.get("ai_reviewed_by") or ""),
            }
        )
    return out


def _score(insight: dict[str, Any], qtokens: set[str]) -> float:
    hay = _tokens(
        " ".join(
            [
                insight.get("task_family") or "",
                insight.get("decision") or "",
                insight.get("approach") or "",
                " ".join(insight.get("steps") or []),
            ]
        )
    )
    if not qtokens or not hay:
        return 0.0
    overlap = len(qtokens & hay)
    return overlap / max(1, min(len(qtokens), 8))


async def recall_insights(query: str, *, limit: int = 3) -> list[dict[str, Any]]:
    """প্রশ্নের সাথে প্রাসঙ্গিক promoted জ্ঞান — সৎ: না থাকলে খালি।

    উৎস দুটি (merge, candidate_id দিয়ে dedupe):
    * ``ai_verified_memories`` — admin/promote-অনুমোদিত;
    * ``ai_decision_candidates`` যেখানে ``status='promoted'`` — Rule-13 validator।
    """
    qtokens = _tokens(query)
    if not qtokens:
        return []
    client = _get_client()
    if client is None:
        return []

    insights: dict[Any, dict[str, Any]] = {}
    seen_ids: set[Any] = set()

    def _identity(item: dict[str, Any]) -> Any:
        return item.get("candidate_id") or f"sn:{item.get('source_number')}"

    try:
        verified = (
            client.table(_VERIFIED_TABLE)
            .select("candidate_id,task_family,decision,reasoning_pattern,promoted_by")
            .limit(_FETCH_LIMIT)
            .execute()
        )
        for item in _rows_to_insights(getattr(verified, "data", None) or []):
            insights[f"v:{item.get('candidate_id')}"] = item
            seen_ids.add(_identity(item))
    except Exception as exc:
        logger.warning(f"[knowledge-recall] {_VERIFIED_TABLE} unreadable (skipping honestly): {exc}")

    try:
        candidates = (
            client.table(_CANDIDATES_TABLE)
            .select("id,source_number,task_family,decision,record_json,ai_reviewed_by")
            .eq("status", "promoted")
            .limit(_FETCH_LIMIT)
            .execute()
        )
        for row in getattr(candidates, "data", None) or []:
            # বাংলা: candidates-এ pattern থাকে record_json-এর ভেতরে; কেউ সরাসরি
            # reasoning_pattern দিলে সেটিও গ্রহণ (robust — এক row ভাঙলে ব্যাচ যাবে না)।
            record = row.get("record_json") if isinstance(row.get("record_json"), dict) else {}
            pattern = record.get("reasoning_pattern") or row.get("reasoning_pattern")
            built = _rows_to_insights(
                [
                    {
                        "id": row.get("id"),
                        "source_number": row.get("source_number"),
                        "task_family": row.get("task_family"),
                        "decision": row.get("decision"),
                        "reasoning_pattern": pattern,
                        "promoted_by": row.get("promoted_by") or row.get("ai_reviewed_by"),
                    }
                ]
            )
            if built:
                item = built[0]
                if _identity(item) not in seen_ids:
                    insights[f"c:{row.get('id')}"] = item
                    seen_ids.add(_identity(item))
    except Exception as exc:
        logger.warning(f"[knowledge-recall] {_CANDIDATES_TABLE} unreadable (skipping honestly): {exc}")

    scored = [( _score(item, qtokens), item) for item in insights.values()]
    scored = [(s, i) for s, i in scored if s > 0]
    scored.sort(key=lambda pair: -pair[0])
    return [item for _, item in scored[: max(1, min(int(limit), 5))]]


def render_insights(insights: list[dict[str, Any]]) -> str:
    """প্রম্পট-ব্লক — প্রমাণসহ (candidate id + promoted-by); খালি হলে খালি স্ট্রিং।"""
    if not insights:
        return ""
    lines = [
        "SYSTEM KNOWLEDGE — lessons from this system's own past work (promoted, "
        "verified records). Reuse what fits; cite nothing that is not listed here:",
    ]
    for item in insights:
        provenance = f"#{item.get('candidate_id') or item.get('source_number') or '?'}"
        who = f", promoted by {item['promoted_by']}" if item.get("promoted_by") else ""
        lines.append(f"- [{provenance}{who}] {item.get('task_family')}: {item.get('approach')}")
        if item.get("steps"):
            steps = "; ".join(f"({i}) {s}" for i, s in enumerate(item["steps"], start=1))
            lines.append(f"  steps: {steps}")
        if item.get("stop_conditions"):
            lines.append(f"  never violate: {'; '.join(item['stop_conditions'])}")
        if item.get("alternatives_rejected"):
            lines.append(f"  already rejected: {'; '.join(item['alternatives_rejected'])}")
    return "\n".join(lines)
