#!/usr/bin/env python3
"""AI reviewer panel for the advisory PR review — benefit + security scores (owner decision, 2026-12-11).

বাংলা: আগে title-এর % ছিল model-এর "আস্থা" × panel-সম্মতি — মানের নম্বর নয়; ২ জনের ভাগ-রায়ে অর্ধেক হয়ে যেত
(#2134: কোড একই, শুধু CI-গোলমালে MERGE 96% → CHANGES 47% → MERGE 99%)। এখন:

* **উপকার (value, 0–100)** — প্রকল্পের জন্য কতটা আসল উন্নতি। title-এর % এটাই।
* **নিরাপত্তা-ঝুঁকি (security_risk, 0–100)** — secret/auth/permission/injection/supply-chain।
* regression-ঝুঁকি আলাদা score নয় — CI-ই test চালিয়ে সেটা প্রমাণ করে।

Token সাশ্রয় (escalation): প্রথমে **একটি** model; তার রায় স্পষ্ট (MERGE, ঝুঁকি কম, উপকার যথেষ্ট) হলে থামে।
সন্দেহ থাকলে তবেই পরের আলাদা model (`panel_size` পর্যন্ত, মোট call ≤ `max_llm_attempts`)।
একাধিক রায়: recommendation সংখ্যাগরিষ্ঠ (সমানে কঠোরতর; MERGE-এ কারও আপত্তি → REVIEW); উপকার = median;
নিরাপত্তা-ঝুঁকি = সর্বোচ্চ (কঠোর দিক)। শুধু পরামর্শ — কোনো gate নয়।
"""

from __future__ import annotations

from typing import Any, Callable

Provider = dict[str, str]
RECOMMENDATIONS = ("MERGE", "REVIEW", "CHANGES", "CLOSE")
STRICTNESS = {name: rank for rank, name in enumerate(RECOMMENDATIONS)}
CLEAR_VALUE = 50       # বাংলা: এর নিচে উপকার → দ্বিতীয় মত নেওয়া হয়
SECURITY_DOUBT = 40    # বাংলা: এর বেশি ঝুঁকি → দ্বিতীয় মত + অন্তত REVIEW
SECURITY_BLOCK = 70    # বাংলা: এর বেশি ঝুঁকি → অন্তত CHANGES
LOW_VALUE = 40         # বাংলা: এর নিচে উপকার → অন্তত REVIEW + hold:needs-fix (ai_value_hold, owner ১২-১১)


def score(review: dict | None, key: str) -> int | None:
    """0–100 পূর্ণসংখ্যা; কিছু model 0.87 লেখে, 87 নয় — দুটোই গ্রহণ। অবৈধ/অনুপস্থিত → None।"""
    try:
        value = float((review or {}).get(key))
    except (TypeError, ValueError):
        return None
    value = value * 100 if 0 < value <= 1 else value
    return int(round(min(max(value, 0.0), 100.0)))


def clear(review: dict) -> bool:
    """বাংলা: একক রায়ই যথেষ্ট কি না — MERGE, নিরাপত্তা-ঝুঁকি কম, উপকার যথেষ্ট; নইলে দ্বিতীয় model।"""
    value, risk = score(review, "value"), score(review, "security_risk")
    return (review.get("recommendation") == "MERGE" and value is not None and value >= CLEAR_VALUE
            and risk is not None and risk < SECURITY_DOUBT)


def ask_panel(prompt: str, pol: dict, providers: list[Provider], excluded: set[str],
              call: Callable[[Provider, str], str | None],
              parse: Callable[[str | None], Any],
              vendor: Callable[[Provider], str] = lambda p: str(p.get("name"))) -> list[tuple[dict, str]]:
    """বাংলা: প্রতি আলাদা model-এ একটি বৈধ রায় — স্পষ্ট প্রথম রায়ে থামে (escalation)।

    স্বাধীন মত: যে vendor (google, meta …) ইতিমধ্যে রায় দিয়েছে বা ২ বার ব্যর্থ, অন্য vendor বাকি থাকলে তাকে বাদ।
    """
    size = max(1, int(pol.get("panel_size", 3)))
    escalate = bool(pol.get("panel_escalate", True))
    budget = int(pol["max_llm_attempts"])
    votes: list[tuple[dict, str]] = []
    done: set[str] = set()
    spent: dict[str, int] = {}  # বাংলা: vendor → রায় বা ব্যর্থতার সংখ্যা
    voted: set[str] = set()
    attempts = 0
    for index, provider in enumerate(providers):
        model = f"{provider.get('name')}/{provider.get('model')}"
        if provider.get("model") in excluded or model in done:
            continue
        if attempts >= budget or len(votes) >= size or (escalate and len(votes) == 1 and clear(votes[0][0])):
            break
        who = vendor(provider)
        if who in voted or spent.get(who, 0) >= 2:
            rest = {vendor(p) for p in providers[index + 1:] if p.get("model") not in excluded}
            if rest - voted - {v for v, n in spent.items() if n >= 2}:
                continue  # বাংলা: অন্য vendor বাকি — আগে তার মত
        attempts += 1
        spent[who] = spent.get(who, 0) + 1
        parsed = parse(call(provider, prompt))
        if isinstance(parsed, dict) and str(parsed.get("recommendation", "")).upper() in RECOMMENDATIONS:
            parsed["recommendation"] = str(parsed["recommendation"]).upper()
            votes.append((parsed, model))
            done.add(model)
            voted.add(who)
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
    majority = [review for review, _ in votes if review["recommendation"] == winner]
    dissent = winner == "MERGE" and any(STRICTNESS[r["recommendation"]] >= STRICTNESS["CHANGES"] for r, _ in votes)
    values = sorted(v for v in (score(r, "value") for r, _ in votes) if v is not None)
    risks_scores = [v for v in (score(r, "security_risk") for r, _ in votes) if v is not None]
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
    merged = dict(majority[0])
    merged.pop("confidence", None)
    merged.update({
        "recommendation": "REVIEW" if dissent else winner,
        # বাংলা: median — একজনের চরম নম্বর গড়কে টানে না; জোড় সংখ্যায় নিচের মধ্যমা (রক্ষণশীল)।
        "value": values[(len(values) - 1) // 2] if values else None,
        "security_risk": max(risks_scores) if risks_scores else None,
        "risks": risks,
        "agreement": f"{len(majority)}/{len(votes)}",
        "dissent": dissent,
        "panel": [{"model": model, "recommendation": r["recommendation"], "value": score(r, "value"),
                   "security_risk": score(r, "security_risk")} for r, model in votes],
    })
    return merged


def score_overrides(review: dict | None) -> tuple[str, list[str]]:
    """বাংলা: score থেকে ন্যূনতম রায় (শুধু কঠোর দিকে) + কারণ — combine() LLM-রায়ের সাথে max নেয়।"""
    floor, reasons = "MERGE", []
    risk, value = score(review, "security_risk"), score(review, "value")
    if risk is not None and risk >= SECURITY_BLOCK:
        floor = "CHANGES"
        reasons.append(f"নিরাপত্তা-ঝুঁকি {risk}/100 (≥{SECURITY_BLOCK}) — merge-এর আগে ঠিক করা দরকার")
    elif risk is not None and risk >= SECURITY_DOUBT:
        floor = "REVIEW"
        reasons.append(f"নিরাপত্তা-ঝুঁকি {risk}/100 (≥{SECURITY_DOUBT}) — admin মনোযোগ দিয়ে দেখুন")
    if value is not None and value < LOW_VALUE:
        floor = max(floor, "REVIEW", key=STRICTNESS.get)
        reasons.append(f"উপকার মাত্র {value}/100 — merge-এর মতো যথেষ্ট লাভ দেখা যাচ্ছে না")
    return floor, reasons


def panel_lines(review: dict | None, sanitize: Callable[[Any, int], str]) -> list[str]:
    """বাংলা: কমেন্টে প্রতিটি reviewer-এর রায় — admin দেখেন কে কী বলেছে (একজন হলে লাইন নয়)।"""
    panel = (review or {}).get("panel") or []
    if len(panel) < 2:
        return []

    def num(value: Any) -> str:
        return "?" if value is None else str(int(value))

    lines = [f"**AI panel ({sanitize(review.get('agreement'), 10)} সম্মত):** " + " · ".join(
        f"`{sanitize(p['model'], 60)}` {sanitize(p['recommendation'], 10)} "
        f"উপকার {num(p.get('value'))} / ঝুঁকি {num(p.get('security_risk'))}" for p in panel)]
    if review.get("dissent"):
        lines.append("- ⚖️ সংখ্যাগরিষ্ঠ MERGE বললেও অন্তত একজন reviewer আপত্তি করেছেন — তাই REVIEW।")
    return lines
