"""core/services/contacts/resolver.py — Contact matching + deterministic gate.

বাংলা (T1): প্ল্যান ধাপ ২+৩ — কন্টাক্ট খোঁজা এবং **LLM-বাইপাস** disambiguation
gate। নিয়ম (owner-এর প্ল্যান অনুযায়ী, hard-coded):

* ``candidates > 1`` বা মিল কেবল LOW-confidence (substring) হলে → ``choices``
  (choice card / HITL — T2-তে suspend_for_approval-এর সাথে যুক্ত হবে);
* ঠিক এক HIGH-confidence মিল হলে → ``auto`` — **তবে দুটি শর্তে নয়**
  (issue #1996): ক) alias auto kill-switch ``CONTACTS_ALIAS_AUTO`` OFF থাকলে,
  খ) প্রশ্ন ছোট/বহু-অর্থের alias টোকেন হলে ("pa"/"ma"/"maa"/"bore"…) —
  দুই ক্ষেত্রেই সৎ ``ambiguous`` + ``reason`` — কখনো নীরব অনুমান নয়;
* কিছু না মিললে → ``not_found``।

কখনো গেস করা হয় না — status/confidence সবসময় সৎ।
"""
from __future__ import annotations

from typing import Any

from core.services.contacts.alias_graph import (
    alias_auto_enabled,
    alias_group,
    alias_variants,
    is_ambiguous_alias_token,
    normalize_name,
)

#: endpoint ধরন যেগুলো T1-এ শনাক্ত হয় (send-bridge T3-এ বিস্তৃত হবে)。
KNOWN_ENDPOINT_TYPES = ("phone", "mail", "telegram", "whatsapp", "sms")


def _endpoint_matches_kind(endpoint: dict[str, Any], kind: str) -> bool:
    if kind in ("", "any", None):
        return True
    return str(endpoint.get("type") or "").strip().lower() == kind


def _contact_endpoints(contact: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    endpoints = [
        {"type": str(e.get("type") or ""), "value": str(e.get("value") or ""), "label": str(e.get("label") or "")}
        for e in (contact.get("endpoints") or [])
        if isinstance(e, dict) and _endpoint_matches_kind(e, kind)
    ]
    return endpoints


def resolve_contact(
    query: str,
    contacts: list[dict[str, Any]],
    kind: str = "any",
    limit: int = 5,
) -> dict[str, Any]:
    """নাম/সম্পর্ক-প্রতিশব্দ → candidate কন্টাক্ট-তালিকা + সৎ confidence।

    মিলের স্তর (উচ্চ থেকে নিচ):
      HIGH: normalized নাম সরাসরি মিল; সম্পর্ক-গ্রুপের যেকোনো variant মিল;
            কন্টাক্টের সংরক্ষিত alias মিল।
      LOW : substring (এ-দিক-ও-দিক) — বহু ভুল-ধরার সম্ভাবনা → সবসময় choices।
    """
    variants = alias_variants(query)
    if not variants:
        return _shape("not_found", "LOW", [], query, kind)

    matched: dict[str, dict[str, Any]] = {}
    for contact in contacts or []:
        if not isinstance(contact, dict):
            continue
        endpoints = _contact_endpoints(contact, kind)
        if kind not in ("", "any", None) and not endpoints:
            continue  # এই ধরনের endpoint-ই নেই — এই kind-এ প্রার্থীই নয়
        name_norm = normalize_name(str(contact.get("name") or ""))
        alias_norms = {normalize_name(str(a)) for a in (contact.get("aliases") or [])}
        band = None
        via = None
        if name_norm and name_norm in variants:
            band, via = "HIGH", "name"
        elif alias_norms & set(variants):
            band, via = "HIGH", "alias"
        elif alias_group(query) is not None:
            # সম্পর্ক-শব্দ কিন্তু এই কন্টাক্টের নাম/alias মেলেনি — substring
            # শুধু তখনই দেখা, নইলে "mom" প্রশ্নে "Mohammad" মিলে যেত।
            pass
        if band is None:
            hay = f"{name_norm} {' '.join(sorted(alias_norms))}".strip()
            if any(v and v in hay for v in variants):
                band, via = "LOW", "substring"
        if band is None:
            continue
        cid = str(contact.get("id") or contact.get("name") or "")
        if cid in matched:
            continue
        matched[cid] = {
            "id": cid,
            "name": str(contact.get("name") or ""),
            "endpoints": endpoints,
            "matched_via": via,
            "confidence": band,
            "alias_group": alias_group(query),
        }

    candidates = list(matched.values())[: max(1, int(limit or 5))]
    if not candidates:
        return _shape("not_found", "LOW", [], query, kind)
    if len(candidates) == 1 and candidates[0]["confidence"] == "HIGH":
        # বাংলা (issue #1996): এক-HIGH auto গেটের দুটি সৎ শর্ত — kill-switch ও
        # ছোট/বহু-অর্থের alias টোকেন; দুই ক্ষেত্রেই choices/HITL, গেস নয়।
        if not alias_auto_enabled():
            return _shape("ambiguous", "HIGH", candidates, query, kind, reason="alias_auto_disabled")
        if is_ambiguous_alias_token(query):
            return _shape("ambiguous", "HIGH", candidates, query, kind, reason="ambiguous_alias_token")
        return _shape("resolved", "HIGH", candidates, query, kind)
    # বহু প্রার্থী, বা এক প্রার্থীও substring-জাত → ইচ্ছাকৃত দ্বিধা।
    confidence = "HIGH" if all(c["confidence"] == "HIGH" for c in candidates) else "LOW"
    return _shape("ambiguous", confidence, candidates, query, kind)


def _shape(
    status: str,
    confidence: str,
    candidates: list[dict[str, Any]],
    query: str,
    kind: str,
    reason: str | None = None,
) -> dict[str, Any]:
    shaped = {
        "status": status,
        "confidence": confidence,
        "query": str(query or ""),
        "kind": str(kind or "any"),
        "candidates": candidates,
        "needs_choices": status == "ambiguous",
    }
    # বাংলা: reason শুধু থাকলে যোগ হয় — বিদ্যমান consumer-দের জন্য additive চুক্তি।
    if reason:
        shaped["reason"] = reason
    return shaped


def gate_decision(resolve_result: dict[str, Any]) -> dict[str, Any]:
    """Deterministic disambiguation gate (প্ল্যান ধাপ ৩) — LLM-এর হাতে নয়।

    ``resolve_contact``-এর ফল থেকে চূড়ান্ত সিদ্ধান্ত:
      auto     → ঠিক এক HIGH প্রার্থী; execute যেতে পারে (T3-এ preview+confirm R2);
      choices  → ইচ্ছাকৃত দ্বিধা — কল/সেন্ড ব্লক, ইউজারকে প্রার্থী-তালিকা;
      not_found→ কেউ মেলেনি — সৎ বার্তা, গেস নয়।
    """
    status = str((resolve_result or {}).get("status") or "not_found")
    decision = {"resolved": "auto", "ambiguous": "choices", "not_found": "not_found"}.get(status, "not_found")
    return {
        "decision": decision,
        "needs_choices": decision == "choices",
        "block_send": decision in ("choices", "not_found"),
        "candidates": (resolve_result or {}).get("candidates") or [],
        "confidence": str((resolve_result or {}).get("confidence") or "LOW"),
    }
