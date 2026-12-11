#!/usr/bin/env python3
"""Multi-reviewer AI panel for the advisory PR review (owner request, 2026-12).

বাংলা: একটি LLM-এর একক রায় ভুল/hallucination হতে পারে। তাই একই prompt **আলাদা আলাদা model**-কে
(`panel_size` জন, ডিফল্ট ৩) দেওয়া হয়, তারপর:

* রায় = সংখ্যাগরিষ্ঠ recommendation; সমান ভোটে কঠোরতর (MERGE < REVIEW < CHANGES < CLOSE)।
* ভিন্নমত escalation: সংখ্যাগরিষ্ঠ MERGE কিন্তু কেউ CHANGES/CLOSE বললে অন্তত REVIEW — একজনের আপত্তিও
  admin দেখেন, নরম দিকে কখনো নয়।
* আস্থা = সংখ্যাগরিষ্ঠ reviewer-দের গড় confidence × সম্মতির অনুপাত (৩-এ ২ সম্মত → ×⅔)।
* risk = সব reviewer-এর risk একত্রে (dedup) — `combine()` পরে PR-এর বাইরের ফাইল বাদ দেয়।

খরচ-সীমা: মোট LLM call `max_llm_attempts`-এর বেশি নয়; একই model-এর পরের key শুধু আগেরটি ব্যর্থ হলে।
একজনও উত্তর না দিলে None (আগের মতোই deterministic-only review)। শুধু পরামর্শ — কোনো gate নয়।
"""

from __future__ import annotations

from typing import Any, Callable

Provider = dict[str, str]
RECOMMENDATIONS = ("MERGE", "REVIEW", "CHANGES", "CLOSE")
STRICTNESS = {name: rank for rank, name in enumerate(RECOMMENDATIONS)}


def _confidence(review: dict) -> float:
    try:
        value = float(review.get("confidence"))
    except (TypeError, ValueError):
        return 0.0
    value = value / 100 if value > 1 else value  # বাংলা: কিছু model 87 লেখে, 0.87 নয়
    return min(max(value, 0.0), 1.0)


def ask_panel(prompt: str, pol: dict, providers: list[Provider], excluded: set[str],
              call: Callable[[Provider, str], str | None],
              parse: Callable[[str | None], Any]) -> list[tuple[dict, str]]:
    """বাংলা: প্রতি আলাদা (provider, model)-এ একটি বৈধ রায় — `panel_size` জন বা attempt-সীমা পর্যন্ত।"""
    size = max(1, int(pol.get("panel_size", 3)))
    budget = int(pol["max_llm_attempts"])
    votes: list[tuple[dict, str]] = []
    done: set[str] = set()
    attempts = 0
    for provider in providers:
        model = f"{provider.get('name')}/{provider.get('model')}"
        if provider.get("model") in excluded or model in done:
            continue
        if attempts >= budget or len(votes) >= size:
            break
        attempts += 1
        parsed = parse(call(provider, prompt))
        if isinstance(parsed, dict) and str(parsed.get("recommendation", "")).upper() in RECOMMENDATIONS:
            parsed["recommendation"] = str(parsed["recommendation"]).upper()
            votes.append((parsed, model))
            done.add(model)
    return votes


def aggregate(votes: list[tuple[dict, str]]) -> dict | None:
    """বাংলা: panel-এর রায় এক review-dict-এ (ai_pr_review-এর একই আকার + `panel`/`agreement`)।"""
    if not votes:
        return None
    tally: dict[str, int] = {}
    for review, _ in votes:
        tally[review["recommendation"]] = tally.get(review["recommendation"], 0) + 1
    top = max(tally.values())
    winner = max((rec for rec, n in tally.items() if n == top), key=STRICTNESS.get)
    majority = [(review, model) for review, model in votes if review["recommendation"] == winner]
    dissent = winner == "MERGE" and any(STRICTNESS[r["recommendation"]] >= STRICTNESS["CHANGES"] for r, _ in votes)
    final = "REVIEW" if dissent else winner
    lead = max(majority, key=lambda item: _confidence(item[0]))[0]
    confidence = sum(_confidence(r) for r, _ in majority) / len(majority) * (len(majority) / len(votes))
    risks: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for review, _ in votes:
        for risk in review.get("risks") or []:
            if not isinstance(risk, dict):
                continue
            key = (str(risk.get("file") or ""), str(risk.get("issue_bn") or "")[:80])
            if key not in seen:
                seen.add(key)
                risks.append(risk)
    merged = dict(lead)
    merged.update({
        "recommendation": final,
        "confidence": round(confidence, 2),
        "risks": risks,
        "agreement": f"{len(majority)}/{len(votes)}",
        "dissent": dissent,
        "panel": [{"model": model, "recommendation": r["recommendation"], "confidence": round(_confidence(r), 2)}
                  for r, model in votes],
    })
    return merged


def panel_lines(review: dict | None, sanitize: Callable[[Any, int], str]) -> list[str]:
    """বাংলা: কমেন্টে প্রতিটি reviewer-এর রায় — admin দেখেন কে কী বলেছে।"""
    panel = (review or {}).get("panel") or []
    if len(panel) < 2:
        return []
    lines = [f"**AI panel ({sanitize(review.get('agreement'), 10)} সম্মত):** " + " · ".join(
        f"`{sanitize(p['model'], 60)}` {sanitize(p['recommendation'], 10)} {float(p['confidence']):.0%}" for p in panel)]
    if review.get("dissent"):
        lines.append("- ⚖️ সংখ্যাগরিষ্ঠ MERGE বললেও অন্তত একজন reviewer আপত্তি করেছেন — তাই REVIEW।")
    return lines
