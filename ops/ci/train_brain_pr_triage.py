#!/usr/bin/env python3
"""Train Tiny Brain PR-triage Naive Bayes from mined dataset (P2) + gate report.

বাংলা (2026-12-26, TINY-BRAIN-PR-REVIEW-PLAN §7): miner-এর JSONL dataset
(features + panel final label) দিয়ে stdlib Gaussian NB প্রশিক্ষণ। Eval split-এ
gate মাপা হয় — plan-এর শর্ত: agreement ≥85%, CLOSE recall ≥90%, secret recall
≥90%, abstain ≤30%। Gate fail হলে exit 1 (model artifact তবু লেখা হয়, কিন্তু
production-এ BRAIN_TRIAGE_NB_MODEL চালু করা যাবে না যতক্ষণ gate পাস না হয়)।

Usage:
  python ops/ci/train_brain_pr_triage.py --dataset pr_review_dataset.jsonl \
      --model-out brain_pr_triage_model.json --report-out train_report.json
"""
from __future__ import annotations

import argparse
import json
import math
from typing import Any

try:  # বাংলা: vectorize contract brain_pr_triage-এই SSOT (dual-mode import)
    from . import brain_pr_triage as brain
except ImportError:
    import brain_pr_triage as brain  # type: ignore[no-redef]

FEATURES = [
    "n_files", "additions", "deletions", "churn", "test_ratio", "admin_path_count",
    "secret_hits", "title_len", "ci_state_ord", "ci_failed",
    "workflow_touch", "docs_only", "secret_test_only", "revert_signal", "author_bot",
    "frac_src", "frac_ops_ci", "frac_docs",
    "dup_basename_count", "sys_path_mutation_count", "new_module_orphan_count",
]
# বাংলা (v4): author_merge_rate FEATURE নয় — dataset v3 eval-এ NB প্রায় সব
# MERGE বলছিল (dominant author prior + class prior মিলে collapse); author_stats
# artifact-এ থাকে (ভবিষ্যৎ rules/calibration-এর জন্য), NB likelihood-এ নয়।
TEMPERATURE_GRID = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0)
GATE = {"agreement": 0.85, "close_recall": 0.90, "secret_recall": 0.90, "abstain_max": 0.30}
VAR_SMOOTHING = 1e-6


def load_rows(path: str) -> list[dict[str, Any]]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def model_constituents(row: dict[str, Any]) -> list[str]:
    """Panel row-এর teacher তালিকা: ``model`` comma-joined হলে constituent-গুলো।"""
    return [s.strip() for s in str(row.get("model") or "").split(",") if s.strip()]


def has_degenerate_constituent(row: dict[str, Any], degenerate: set[str]) -> bool:
    return any(c in degenerate for c in model_constituents(row))


def filter_degenerate_teachers(rows: list[dict[str, Any]], min_rows: int = 5) -> tuple[list[dict[str, Any]], list[str]]:
    """যে teacher model ≥min_rows-এ শুধু ১টি লেবেল (যেমন 100% REVIEW) দেয়, তা বাদ।

    বাংলা (v6): cohere/command-r-08-2024 ৪২/৪২ সারিই REVIEW দিয়েছে (0 MERGE/CHANGES) —
    কোনো discriminative signal নেই। হার্ডকোড মডেল-নাম নয়, জিরো-এনট্রপি teacher
    স্বয়ংক্রিয়ভাবে চিহ্নিত করে বাদ দেওয়া হয় এবং report-এ স্বচ্ছভাবে দেখানো হয়।

    বাংলা (v11, run#8 lesson): detection শুধু single-teacher (pure) row দিয়ে —
    panel row-এ constituent হিসেবে উপস্থিতি গণনা করলে gemini-ও ভুলভাবে degenerate
    হয়ে যেত। Exclusion constituent-aware: সব constituent degenerate হলে row বাদ;
    mixed panel row (যেমন "cohere/…, gemini/…") filter-এ থাকে (eval honesty-র
    জন্য), কিন্তু train থেকে আলাদাভাবে বাদ যায় (unattributable label —
    main()-এ degenerate_panel_train_excluded)।
    """
    by_model: dict[str, set[str]] = {}
    counts: dict[str, int] = {}
    for r in rows:
        consts = model_constituents(r)
        lbl = str(r.get("label") or "").upper()
        if len(consts) != 1 or not lbl:
            continue
        m = consts[0]
        counts[m] = counts.get(m, 0) + 1
        by_model.setdefault(m, set()).add(lbl)
    degenerate = sorted(m for m, lbls in by_model.items()
                        if counts.get(m, 0) >= min_rows and len(lbls) <= 1)
    if not degenerate:
        return rows, []
    deg_set = set(degenerate)
    return [r for r in rows
            if not (model_constituents(r)
                    and all(c in deg_set for c in model_constituents(r)))], degenerate


def split_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """split field থাকলে সেটাই; না থাকলে created_at অনুযায়ী শেষ 20% eval।"""
    if rows and all(r.get("split") in ("train", "eval") for r in rows):
        return ([r for r in rows if r["split"] == "train"],
                [r for r in rows if r["split"] == "eval"])
    ordered = sorted(rows, key=lambda r: (r.get("created_at") or "", r.get("pr_number") or 0))
    cut = int(round(len(ordered) * 0.8))
    return ordered[:cut], ordered[cut:]


def compute_author_stats(rows: list[dict[str, Any]]) -> tuple[dict[str, float], float]:
    """Train-period author MERGE-rate (smoothed)। Eval-এর তথ্য কখনো মেশে না।"""
    counts: dict[str, list[int]] = {}
    merges = total = 0
    for r in rows:
        feats = r.get("features") or {}
        bucket = counts.setdefault(str(feats.get("author") or ""), [0, 0])
        bucket[1] += 1
        total += 1
        if str(r.get("label") or "").upper() == "MERGE":
            bucket[0] += 1
            merges += 1
    stats = {a: (m + 2) / (n + 4) for a, (m, n) in counts.items()}
    prior = (merges + 2) / (total + 4) if total else 0.5
    return stats, prior


def fit_temperature(model: dict[str, Any], rows: list[dict[str, Any]]) -> float:
    """Train rows-এ NLL সর্বনিম্ন করে এমন temperature (posterior calibration)।

    বাংলা (v10, run#6 lesson): synthetic rows সংখ্যায় আসল rows-কে ডুবিয়ে দেয়
    (160 বনাম ~70) — synthetic-dominated calibration posterior অতি sharp করে,
    margin-abstain কখনো জাগে না (abstain 0% অথচ clear-precision 50%)। আসল rows
    যথেষ্ট থাকলে (≥10) শুধু সেগুলোতেই fit।
    """
    real = [r for r in rows if r.get("source") != "synthetic"]
    if len(real) >= 10:
        rows = real
    best_t, best_nll = 1.0, float("inf")
    scored = [(brain.nb_log_scores(model, r.get("features") or {}),
               str(r.get("label") or "").upper()) for r in rows]
    for temp in TEMPERATURE_GRID:
        nll = 0.0
        for scores, label in scored:
            if label not in scores:
                continue
            peak = max(scores.values())
            denom = sum(math.exp((v - peak) / temp) for v in scores.values())
            prob = math.exp((scores[label] - peak) / temp) / denom
            nll -= math.log(max(prob, 1e-12))
        if nll < best_nll:
            best_nll, best_t = nll, temp
    return best_t


def train_nb(rows: list[dict[str, Any]], version: str = "brain-pr-triage-nb-v1") -> dict[str, Any]:
    classes = sorted({str(r["label"]).upper() for r in rows if r.get("label")})
    author_stats, author_prior = compute_author_stats(rows)
    params: dict[str, Any] = {}
    # বাংলা (v4): balanced (uniform) priors — count-based prior MERGE-সংখ্যাগরিষ্ঠ
    # dataset-এ likelihood-কে ডুবিয়ে সব MERGE বানিয়ে দেয় (v3 per-class recall:
    # MERGE 1.0 / REVIEW 0.06 / CHANGES 0.0)। Uniform prior-এ সিদ্ধান্ত features-এর।
    uniform_log_prior = math.log(1.0 / max(1, len(classes)))
    for cls in classes:
        vecs = [brain.vectorize(brain.inject_author(author_stats, author_prior,
                                                    r.get("features") or {}), FEATURES)
                for r in rows if str(r.get("label") or "").upper() == cls]
        n = len(vecs)
        mean = [sum(v[i] for v in vecs) / n for i in range(len(FEATURES))]
        var = [sum((v[i] - mean[i]) ** 2 for v in vecs) / n + VAR_SMOOTHING
               for i in range(len(FEATURES))]
        params[cls] = {"log_prior": uniform_log_prior, "mean": mean, "var": var, "n": n}
    model: dict[str, Any] = {"version": version, "features": FEATURES, "classes": classes,
                             "params": params, "author_stats": author_stats,
                             "author_prior": author_prior, "priors": "uniform"}
    model["temperature"] = fit_temperature(model, rows)
    text_model = train_text_nb(rows, classes)
    if text_model:
        model["text_nb"] = text_model
        model["text_weight"] = 0.5  # v8: ছোট text model যাতে Gaussian-কে পুরো override না করে
    return model


def evaluate(model: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    # বাংলা: synthetic row কখনো eval-এ নয় — defensively বাদ (gate honesty)।
    rows = [r for r in rows if r.get("source") != "synthetic"]
    agree = close_total = close_hit = leak_total = leak_hit = abstain = 0
    outcome_total = outcome_agree = 0
    rules_agree = actionable_total = actionable_agree = 0
    clear_total = clear_hit = rules_clear_total = rules_clear_hit = 0
    per_class: dict[str, dict[str, int]] = {}
    by_teacher: dict[str, dict[str, Any]] = {}
    # বাংলা (v10 ablation): hybrid বনাম Gaussian-only বনাম text-only আলাদা মাপ —
    # পরের run-এই দেখা যাবে কোন component সাহায্য/ক্ষতি করছে (run#5/#6-এ পতন ছিল)।
    gaussian_model = {k: v for k, v in model.items() if k != "text_nb"}
    gaussian_agree = 0
    text_agree = text_total = 0
    eval_rows_detail: list[dict[str, Any]] = []
    for r in rows:
        feats = r.get("features") or {}
        label = str(r.get("label") or "").upper()
        nb_feats = {**feats, "title": r.get("title") or "", "paths": r.get("paths") or []}
        pred = brain.predict_nb(model, nb_feats)
        rec = pred["recommendation"]
        if brain.predict_nb(gaussian_model, nb_feats)["recommendation"] == label:
            gaussian_agree += 1
        text_scores = (brain.text_log_scores(model["text_nb"], nb_feats)
                       if model.get("text_nb") and (nb_feats.get("title") or nb_feats.get("paths")) else {})
        if text_scores:
            text_total += 1
            if max(text_scores, key=text_scores.get) == label:
                text_agree += 1
        eval_rows_detail.append({
            "pr_number": r.get("pr_number"), "repo": r.get("repo"), "label": label,
            "pred": rec, "tier": pred.get("tier"), "confidence": pred.get("confidence"),
            "abstain": bool(pred.get("abstain")), "teacher_model": str(r.get("model") or "unknown"),
            "title": str(r.get("title") or "")[:80]})
        stats = per_class.setdefault(label, {"total": 0, "hit": 0})
        stats["total"] += 1
        # বাংলা (v5): teacher model অনুযায়ী breakdown — cohere বনাম gemini label shift
        # আলাদা করে দেখতে সাহায্য করে।
        teacher = str(r.get("model") or "unknown")
        t_bucket = by_teacher.setdefault(teacher, {"n": 0, "agree": 0, "labels": {}})
        t_bucket["n"] += 1
        t_bucket["labels"][label] = t_bucket["labels"].get(label, 0) + 1
        if rec == label:
            agree += 1
            stats["hit"] += 1
            t_bucket["agree"] += 1
        # বাংলা: rules-v1 baseline একই eval-এ — NB rules-কে হারাতে না পারলে
        # model বদলানোর কোনো অর্থ নেই (shadow-তে rules-ই live)।
        rules_pred = brain.predict(feats)
        if rules_pred["recommendation"] == label:
            rules_agree += 1
        if rules_pred.get("tier") == "clear":
            rules_clear_total += 1
            if label == "MERGE":
                rules_clear_hit += 1
        if label != "REVIEW":
            actionable_total += 1
            if rec == label:
                actionable_agree += 1
        if pred.get("tier") == "clear":
            # বাংলা (P3-এর আসল সংখ্যা): brain clear বললে panel সত্যিই MERGE বলত কিনা —
            # overall agreement-এর চেয়ে clear-precision-ই panel-skip সিদ্ধান্ত চালায়।
            clear_total += 1
            if label == "MERGE":
                clear_hit += 1
        if label == "CLOSE":
            close_total += 1
            if rec in ("CHANGES", "CLOSE"):
                close_hit += 1
        if int(feats.get("secret_hits") or 0) > 0:
            leak_total += 1
            if rec in ("CHANGES", "CLOSE"):
                leak_hit += 1
        if pred["abstain"]:
            abstain += 1
        outcome = r.get("outcome")
        if outcome in ("merged", "closed"):
            outcome_total += 1
            if (rec == "MERGE") == (outcome == "merged"):
                outcome_agree += 1
    n = max(1, len(rows))
    return {
        "n_eval": len(rows),
        "agreement": round(agree / n, 4),
        "gaussian_only_agreement": round(gaussian_agree / n, 4),
        "text_only_agreement": (round(text_agree / text_total, 4) if text_total else None),
        "text_only_n": text_total,
        "eval_rows": eval_rows_detail[:50],
        "rules_agreement": round(rules_agree / n, 4),
        "actionable_agreement": (round(actionable_agree / actionable_total, 4)
                                 if actionable_total else None),
        "actionable_total": actionable_total,
        "clear_precision": round(clear_hit / clear_total, 4) if clear_total else None,
        "clear_n": clear_total,
        "rules_clear_precision": (round(rules_clear_hit / rules_clear_total, 4)
                                  if rules_clear_total else None),
        "rules_clear_n": rules_clear_total,
        "per_class_recall": {c: (round(v["hit"] / v["total"], 4) if v["total"] else None)
                             for c, v in sorted(per_class.items())},
        "by_teacher_model": {
            m: {"n": v["n"], "agree": v["agree"],
                "agreement": round(v["agree"] / v["n"], 4) if v["n"] else None,
                "labels": dict(sorted(v["labels"].items()))}
            for m, v in sorted(by_teacher.items())
        },
        "close_recall": round(close_hit / close_total, 4) if close_total else None,
        "close_total": close_total,
        "secret_recall": round(leak_hit / leak_total, 4) if leak_total else None,
        "secret_total": leak_total,
        "abstain_rate": round(abstain / n, 4),
        # বাংলা: GitHub outcome (merged/closed) panel label-এর weak proxy —
        # informational; gate-এ গণনা হয় না।
        "outcome_agreement": round(outcome_agree / outcome_total, 4) if outcome_total else None,
        "outcome_n": outcome_total,
    }


def gate_report(metrics: dict[str, Any]) -> dict[str, Any]:
    checks = {
        "agreement": metrics["agreement"] >= GATE["agreement"],
        "abstain": metrics["abstain_rate"] <= GATE["abstain_max"],
        "close_recall": (metrics["close_recall"] is None
                         or metrics["close_recall"] >= GATE["close_recall"]),
        "secret_recall": (metrics["secret_recall"] is None
                          or metrics["secret_recall"] >= GATE["secret_recall"]),
    }
    return {"gate": GATE, "checks": checks, "passed": all(checks.values())}


def synthetic_rows(per_class: int, seed: int = 42) -> list[dict[str, Any]]:
    """Deterministic synthetic train rows — rare class (CHANGES/CLOSE/secret) শেখাতে।

    বাংলা (data-volume lever): আসল dataset-এ CLOSE=0, secret rows প্রায় নেই বলে
    recall মাপা/শেখা দুটোই অসম্ভব ছিল। Synthetic rows শুধু TRAIN-এ যায়
    (split=train, source=synthetic); eval ও gate সর্বদা real rows-এ —
    synthetic কখনো agreement inflate করতে পারে না।
    """
    import random

    rng = random.Random(seed)
    base = {"n_files": 2, "additions": 60, "deletions": 15, "churn": 75, "test_ratio": 0.25,
            "admin_path_count": 0, "secret_hits": 0, "title_len": 30, "ci_state": "passed",
            "ci_kind": "", "workflow_touch": False, "docs_only": False,
            "secret_test_only": False, "revert_signal": False, "author_bot": False,
            "frac_src": 0.6, "frac_ops_ci": 0.0, "frac_docs": 0.0, "author": ""}
    templates = {
        "MERGE": [],
        "REVIEW": [{"revert_signal": True}, {"admin_path_count": 3}],
        "CHANGES": [{"secret_hits": 1}, {"ci_state": "failed", "ci_kind": "code"}],
        "CLOSE": [{"secret_hits": 2, "ci_state": "failed", "ci_kind": "code",
                   "churn": 4000, "additions": 3000, "n_files": 25}],
    }
    # বাংলা (v8 lesson, run 52024475884): synthetic row-এ title/paths ছিল না বলে
    # text-NB প্রায় শুধু MERGE শিখেছিল → CHANGES recall 0। এখন প্রতি class-এর
    # deterministic title/path template — text model সব class-এ টোকেন দেখে।
    text_templates = {
        "MERGE": [("fix quota banner honesty", ["src/quota_banner.ts"]),
                  ("docs refresh readme install steps", ["docs/guide.md"]),
                  ("ci pin actions checkout sha", ["ops/ci/pin_actions.py"]),
                  ("feat shortcut keyboard navigation", ["src/keyboard.ts"])],
        "REVIEW": [("wip explore spike prototype", ["experiments/spike.py"]),
                   ("draft poc evaluate new parser", ["proto/parser_lab.py"])],
        "CHANGES": [("fix failing ci regression test", ["tests/test_color.py"]),
                    ("revert breaking api rename", ["src/api_client.ts"]),
                    ("rotate leaked credential secret cleanup", ["ops/secret_scan.py"])],
        "CLOSE": [("close stale duplicate issue pr", ["ops/ci/stale_close.py"]),
                  ("revert deployed broken bundle rollback", ["apps/web/bundle.js"])],
    }
    rows: list[dict[str, Any]] = []
    idx = 0
    for label, variants in templates.items():
        texts = text_templates.get(label) or text_templates["MERGE"]
        for k in range(per_class):
            feats = dict(base)
            if variants:
                feats.update(variants[k % len(variants)])
            feats["n_files"] = max(1, feats["n_files"] + rng.randint(-1, 3))
            feats["churn"] = max(1, feats["churn"] + rng.randint(-20, 120))
            feats["additions"] = max(0, feats["churn"] - feats["deletions"])
            title, paths = texts[k % len(texts)]
            rows.append({"label": label, "features": feats, "split": "train",
                         "source": "synthetic", "created_at": "synthetic",
                         "pr_number": 10 ** 9 + idx, "repo": "synthetic",
                         "title": title, "paths": list(paths)})
            idx += 1
    return rows


def train_text_nb(rows: list[dict[str, Any]], classes: list[str],
                  alpha: float = 1.0, max_vocab: int = 3000) -> dict[str, Any] | None:
    """Title/path token counts থেকে multinomial NB (stdlib, vocabulary capped)।

    বাংলা: row-এ title/paths না থাকলে (পুরনো dataset) None — hybrid বন্ধ থাকে,
    Gaussian-only artifact তৈরি হয় (backward compatible)।
    """
    index = {c: i for i, c in enumerate(classes)}
    counts: dict[str, list[int]] = {}
    totals = [0] * len(classes)
    seen = 0
    for r in rows:
        label = str(r.get("label") or "").upper()
        if label not in index or not (r.get("title") or r.get("paths")):
            continue
        seen += 1
        for tok in brain.text_tokens(str(r.get("title") or ""), list(r.get("paths") or [])):
            bucket = counts.setdefault(tok, [0] * len(classes))
            bucket[index[label]] += 1
            totals[index[label]] += 1
    if seen == 0 or not counts:
        return None
    ranked = sorted(counts.items(), key=lambda kv: -sum(kv[1]))[:max_vocab]
    return {"alpha": alpha, "classes": classes, "totals": totals,
            "vocab": {tok: vals for tok, vals in ranked}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", default="pr_review_dataset.jsonl")
    ap.add_argument("--model-out", default="brain_pr_triage_model.json")
    ap.add_argument("--report-out", default="brain_pr_triage_report.json")
    ap.add_argument("--augment-per-class", type=int, default=0,
                    help="synthetic train-only rows per class (eval/gate-এ কখনো নয়)")
    args = ap.parse_args(argv)
    rows = load_rows(args.dataset)
    filtered_rows, degenerate_teachers = filter_degenerate_teachers(rows)
    degenerate_excluded = len(rows) - len(filtered_rows)
    deg_set = set(degenerate_teachers)
    train_rows, eval_rows = split_rows(filtered_rows)
    # বাংলা: brain_skip row-এর label brain-এর নিজের prediction — teacher নয়,
    # প্রশিক্ষণ/eval দুটো থেকেই বাদ (self-labeling poisoning রোধ)।
    # বাংলা (v11): degenerate constituent-সহ mixed panel row train থেকে বাদ —
    # panel label কোন teacher-এর তা unattributable (run#8: #2940 train REVIEW);
    # eval-এ row থাকে (সৎ measurement; teacher string detail-তে দৃশ্যমান)।
    panel_train_excluded = sum(
        1 for r in train_rows
        if r.get("features") and r.get("label") and not r.get("brain_skip")
        and has_degenerate_constituent(r, deg_set))
    usable = [r for r in train_rows if r.get("features") and r.get("label") and not r.get("brain_skip")
              and not has_degenerate_constituent(r, deg_set)]
    synth_rows = synthetic_rows(args.augment_per_class) if args.augment_per_class > 0 else []
    usable = usable + synth_rows
    skipped_self_labeled = sum(1 for r in filtered_rows if r.get("brain_skip"))
    if len(usable) < 10:
        raise SystemExit(f"trainable rows too few: {len(usable)} (need >=10 with features+label)")
    model = train_nb(usable)
    metrics = evaluate(model, [r for r in eval_rows if r.get("features") and not r.get("brain_skip")])
    report = {"train_rows": len(usable), "synthetic_train_rows": len(synth_rows),
              "brain_skip_rows_excluded": skipped_self_labeled,
              "degenerate_teachers_excluded": degenerate_teachers,
              "degenerate_rows_excluded": degenerate_excluded,
              "degenerate_panel_train_excluded": panel_train_excluded,
              "metrics": metrics, **gate_report(metrics)}
    with open(args.model_out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, ensure_ascii=False, indent=1)
    with open(args.report_out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False))
    if not report["passed"]:
        print("GATE FAILED — model artifact written for inspection only; "
              "do NOT enable BRAIN_TRIAGE_NB_MODEL in CI yet.")
        return 1
    print("GATE PASSED — artifact ready; wire BRAIN_TRIAGE_NB_MODEL after owner review.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
