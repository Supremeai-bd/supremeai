"""Tiny Brain capability scout — brain নিজের দরকার নিজে চিহ্নিত করে, catalog মেলায়।

বাংলা (সিদ্ধান্ত-কাঠামো): scout দুই উৎস থেকে need বের করে —
(ক) derived: brain_pr_triage_report.json-এর আসল মেট্রিক (per-class recall,
    n_eval, gate, secret recall) + ঐচ্ছিক shadow/compare রিপোর্ট;
(খ) static: project capability-gap তালিকা (doc ingestion, web collection...)।
তারপর curated catalog (config/brain_capability_catalog.json)-এর প্রতিটি
entry-কে active needs-এর বিপরীতে deterministic scoring-এ rank করে।

Honesty/governance: scout **advisory-only** — কিছু install/clone করে না,
কারণ untrusted external code adopt করা fail-closed নীতির বাইরে। Report
owner/HITL review-এর জন্য; adopt করার সিদ্ধান্ত মানুষের (auto_skill_creator
governance একই pattern)। Stdlib-only, কোনো network কল নেই।
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any

# ── Need taxonomy: id → (ব্যাখ্যা, weight) ─────────────────────────────
# Derived needs (brain state থেকে) weight 2.0 — জরুরি সিগন্যাল।
# Static needs (project capability gap) weight 1.0।
NEEDS: dict[str, tuple[str, float]] = {
    "weak_changes_recall": ("CHANGES recall দুর্বল (<0.5)", 2.0),
    "weak_review_recall": ("REVIEW recall দুর্বল (<0.5)", 2.0),
    "eval_too_small": ("eval n < min_eval (20) — gate statistically অসম্ভব", 2.0),
    "low_agreement": ("overall agreement < 0.70", 2.0),
    "secret_recall_low": ("secret recall < 0.90 (secret_total>0)", 2.0),
    "no_close_examples": ("CLOSE examples নেই (close_total=0)", 2.0),
    "shadow_disagreement": ("shadow agreement < 0.50", 2.0),
    "stage2_parse_fail": ("Stage-2 best model parse_fail rate > 0.30", 2.0),
    "doc_ingestion": ("PDF/Office ingestion গুণগত উন্নতি দরকার", 1.0),
    "web_collection": ("web research/collection surface সম্প্রসারণ", 1.0),
    "rag_quality": ("RAG retrieval গুণগত benchmark/উন্নতি", 1.0),
    "browser_automation": ("browser agent capability", 1.0),
    "computer_use": ("computer-use lane ভবিষ্যৎ বিবেচনা", 1.0),
    "agent_memory": ("agent persistent memory/self-evolution pattern", 1.0),
    "skill_authoring": ("agent skill authoring গুণগত উন্নতি", 1.0),
    "agent_workflows": ("agent workflow/orchestration UX reference", 1.0),
    "frontend_design": ("frontend design intelligence", 1.0),
    "security_testing": ("adversarial/security eval", 1.0),
    "mcp_discovery": ("MCP server discovery channel", 1.0),
}

# Static project needs — brain state নির্বিশেষে সক্রিয় (capability gaps)।
STATIC_NEEDS = [
    "doc_ingestion", "web_collection", "rag_quality", "browser_automation",
    "skill_authoring", "agent_memory", "security_testing", "mcp_discovery",
]

# Maturity tier bonus (small, tie-breaking-এর কাছাকাছি)।
TIER_BONUS = {"official": 0.20, "established": 0.15, "trending": 0.25}


def _f(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) else None


def derive_needs(report: dict[str, Any] | None, shadow: dict[str, Any] | None,
                 compare: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Brain state (report/shadow/compare) থেকে derived needs বের করা।"""
    needs: list[dict[str, Any]] = []

    def add(need_id: str, detail: str) -> None:
        needs.append({"id": need_id, "source": "derived", "detail": detail})

    if report:
        metrics = report.get("metrics") or {}
        cv = ((report.get("cv") or {}).get("stratified") or {})
        recalls = metrics.get("per_class_recall") or cv.get("per_class_recall") or {}
        ch = _f(recalls.get("CHANGES"))
        rv = _f(recalls.get("REVIEW"))
        if ch is not None and ch < 0.5:
            add("weak_changes_recall", f"CHANGES recall={ch}")
        if rv is not None and rv < 0.5:
            add("weak_review_recall", f"REVIEW recall={rv}")
        n_eval = metrics.get("n_eval")
        if isinstance(n_eval, int) and n_eval < 20:
            add("eval_too_small", f"n_eval={n_eval} < min_eval=20")
        agr = _f(metrics.get("agreement"))
        if agr is not None and agr < 0.70:
            add("low_agreement", f"eval agreement={agr}")
        sr = _f(metrics.get("secret_recall"))
        if sr is not None and (metrics.get("secret_total") or 0) > 0 and sr < 0.90:
            add("secret_recall_low", f"secret_recall={sr}")
        if metrics.get("close_total") == 0:
            add("no_close_examples", "close_total=0 (real CLOSE rows নেই)")

    if shadow:
        s_agr = _f(shadow.get("agreement"))
        if s_agr is None:
            s_agr = _f((shadow.get("overall") or {}).get("agreement"))
        if s_agr is not None and s_agr < 0.50:
            add("shadow_disagreement", f"shadow agreement={s_agr}")

    if compare:
        best_rate = None
        for _model, res in compare.items():
            if not isinstance(res, dict):
                continue
            total = sum(v for v in res.values() if isinstance(v, (int, float)))
            if total > 0 and isinstance(res.get("parse_fail"), (int, float)):
                rate = res["parse_fail"] / total
                if best_rate is None or rate < best_rate:
                    best_rate = rate
        if best_rate is not None and best_rate > 0.30:
            add("stage2_parse_fail", f"best-model parse_fail rate={round(best_rate, 3)}")

    for nid in STATIC_NEEDS:
        needs.append({"id": nid, "source": "static", "detail": NEEDS[nid][0]})
    return needs


def score_catalog(catalog: list[dict[str, Any]], needs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministic scoring: প্রতিটি entry × active needs।"""
    active = {n["id"]: NEEDS[n["id"]][1] for n in needs if n["id"] in NEEDS}
    scored = []
    for e in catalog:
        matched = [nid for nid in (e.get("addresses_needs") or []) if nid in active]
        score = round(sum(active[m] for m in matched) + TIER_BONUS.get(str(e.get("maturity_tier")), 0.0), 3)
        if score > 0 and matched:
            scored.append({
                "id": e.get("id"), "name": e.get("name"), "kind": e.get("kind"),
                "url": e.get("url"), "repo": e.get("repo"), "score": score,
                "matched_needs": matched, "integration": e.get("integration"),
                "risk": e.get("risk"), "license": e.get("license"),
                "maturity_tier": e.get("maturity_tier"), "notes": e.get("notes"),
            })
    scored.sort(key=lambda r: (-r["score"], str(r["id"])))
    return scored


def build_report(catalog: list[dict[str, Any]], report: dict[str, Any] | None,
                 shadow: dict[str, Any] | None, compare: dict[str, Any] | None,
                 top: int = 8) -> dict[str, Any]:
    needs = derive_needs(report, shadow, compare)
    ranked = score_catalog(catalog, needs)
    matched_any = {m for r in ranked for m in r["matched_needs"]}
    return {
        "advisory_only": True,
        "hitl_required": True,
        "note": "Scout কিছু install করে না — recommendation গুলো owner/HITL review-এর জন্য।",
        "active_needs": needs,
        "unmatched_needs": [n["id"] for n in needs if n["id"] not in matched_any],
        "recommendations": ranked[:top],
        "catalog_size": len(catalog),
    }


def _load_json(path: str | None) -> dict[str, Any] | None:
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return data if isinstance(data, dict) else None


def _markdown(rep: dict[str, Any]) -> str:
    lines = ["## 🧭 Tiny Brain Capability Scout (advisory)", "",
             f"Catalog: {rep['catalog_size']} entries · Active needs: {len(rep['active_needs'])}", "",
             "### Active needs"]
    for n in rep["active_needs"]:
        lines.append(f"- `{n['id']}` ({n['source']}) — {n['detail']}")
    if rep["unmatched_needs"]:
        lines += ["", "### Unmatched needs (catalog-এ এখনো কিছু নেই)",
                  ", ".join(f"`{u}`" for u in rep["unmatched_needs"])]
    lines += ["", "### Ranked recommendations"]
    for i, r in enumerate(rep["recommendations"], 1):
        lines.append(f"{i}. **{r['name']}** (score {r['score']}, {r['integration']}, risk {r['risk']}) "
                     f"→ {', '.join(r['matched_needs'])} · {r['url']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--catalog", default="config/brain_capability_catalog.json")
    ap.add_argument("--report", default=None, help="brain_pr_triage_report.json")
    ap.add_argument("--shadow", default=None, help="shadow_report.json (ঐচ্ছিক)")
    ap.add_argument("--compare", default=None, help="Stage-2 compare JSON (ঐচ্ছিক)")
    ap.add_argument("--out", default=None, help="ranked report JSON আউটপুট")
    ap.add_argument("--top", type=int, default=8)
    args = ap.parse_args(argv)

    with open(args.catalog, encoding="utf-8") as fh:
        catalog = json.load(fh)
    rep = build_report(catalog, _load_json(args.report), _load_json(args.shadow),
                       _load_json(args.compare), top=args.top)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, ensure_ascii=False, indent=2)
    print(_markdown(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
