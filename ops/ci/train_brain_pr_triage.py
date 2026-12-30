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
GATE = {"agreement": 0.85, "close_recall": 0.90, "secret_recall": 0.90, "abstain_max": 0.30,
        # বাংলা (v12): n_eval ছোট হলে agreement অর্থহীন (run#8: n=8, REVIEW=2) —
        # gate পাসের জন্য পর্যাপ্ত eval আকারও শর্ত (per-class ≥2 সহ)।
        "min_eval": 20, "min_per_class": 2}
VAR_SMOOTHING = 1e-6


def load_rows(path: str) -> list[dict[str, Any]]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_seed_rows(path: str) -> list[dict[str, Any]]:
    """Train-only curated seeds (config/brain_pr_triage_seeds.jsonl)।

    বাংলা (train-only curation): হাতে-বাছাই করা বাস্তবসম্মত CHANGES/REVIEW
    উদাহরণ — mined dataset-এ বিরল class-এর সংকেত বাড়াতে। Honesty contract:
    কোড নিজে split="train" ও source="seed" জোর করে দেয় (ফাইলে eval লেখা
    থাকলেও), তাই seed কখনোই eval বা CV folds-এ যেতে পারে না — evaluation
    সর্বদা শুধু আসল mined PR-এর ওপর। ফাইল না থাকলে [] (local run-safe)।
    """
    import os

    if not os.path.exists(path):
        return []
    rows = load_rows(path)
    for i, r in enumerate(rows):
        r["split"] = "train"
        r["source"] = "seed"
        r.setdefault("created_at", "seed")
        r.setdefault("repo", "curated-seed")
        if not isinstance(r.get("pr_number"), int) or r["pr_number"] >= 0:
            r["pr_number"] = -(i + 1)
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
    rows = [r for r in rows if r.get("source") not in ("synthetic", "seed")]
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
        # বাংলা (v12): raw counts — CV fold-pooling ও gate sufficient-data check-এর জন্য।
        "agree_n": agree,
        "clear_hit_n": clear_hit,
        "abstain_n": abstain,
        "per_class_n": {c: v["total"] for c, v in sorted(per_class.items())},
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
    per_class_n = metrics.get("per_class_n") or {}
    checks = {
        "agreement": metrics["agreement"] >= GATE["agreement"],
        "abstain": metrics["abstain_rate"] <= GATE["abstain_max"],
        "close_recall": (metrics["close_recall"] is None
                         or metrics["close_recall"] >= GATE["close_recall"]),
        "secret_recall": (metrics["secret_recall"] is None
                          or metrics["secret_recall"] >= GATE["secret_recall"]),
        # বাংলা (v12): ছোট eval-এ উচ্চ agreement কাকতালীয় হতে পারে (run#8 n=8)।
        "sufficient_data": (metrics.get("n_eval", 0) >= GATE["min_eval"]
                            and all(n >= GATE["min_per_class"] for n in per_class_n.values())),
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


def bootstrap_synth_rows(real_rows: list[dict[str, Any]], per_class: int, seed: int = 42) -> list[dict[str, Any]]:
    """Real-row bootstrap+jitter synthetic — hand-template-এর বদলে (v12)।

    বাংলা (run#8 deep-research): stratified CV-তে hand-template synthetic REVIEW
    recall 0.61→0.17 ধ্বংস করছিল (template REVIEW prototype বাস্তব বণ্টনের সাথে
    মেলে না); real-row bootstrap-এ REVIEW recall 0.72, clear-precision 0.93+।
    Class-এ real row ≥3 হলে ওই class-এর আসল row থেকে bootstrap; নইলে template
    fallback (CLOSE/secret শিক্ষার জন্য)। Risk features (secret/revert/ci)
    source থেকে হুবহু — jitter শুধু count/ratio-তে, যাতে risk semantics না ভাঙে।
    Deterministic (seed 42); প্রতিটি row-এ synth_origin marker।
    """
    import random

    rng = random.Random(seed)
    by_class: dict[str, list[dict[str, Any]]] = {}
    for r in real_rows:
        by_class.setdefault(str(r.get("label") or "").upper(), []).append(r)
    templates: dict[str, list[dict[str, Any]]] = {}
    for t in synthetic_rows(per_class, seed):
        templates.setdefault(str(t["label"]).upper(), []).append(t)
    count_feats = ("n_files", "additions", "deletions", "admin_path_count", "title_len")
    ratio_feats = ("test_ratio", "frac_src", "frac_ops_ci", "frac_docs")
    out: list[dict[str, Any]] = []
    idx = 0
    for cls in ("MERGE", "REVIEW", "CHANGES", "CLOSE"):
        pool = by_class.get(cls) or []
        if len(pool) < 3:
            for t in templates.get(cls, [])[:per_class]:
                out.append({**t, "synth_origin": "template"})
                idx += 1
            continue
        for k in range(per_class):
            src = pool[rng.randrange(len(pool))]
            feats = dict(src.get("features") or {})
            for key in count_feats:
                if isinstance(feats.get(key), (int, float)):
                    jittered = feats[key] * math.exp(rng.gauss(0, 0.18))
                    feats[key] = max(1 if key == "n_files" else 0, round(jittered))
            feats["churn"] = int(feats.get("additions") or 0) + int(feats.get("deletions") or 0)
            for key in ratio_feats:
                if isinstance(feats.get(key), (int, float)):
                    feats[key] = round(min(1.0, max(0.0, feats[key] + rng.gauss(0, 0.08))), 3)
            out.append({**src, "features": feats, "source": "synthetic", "synth_origin": "bootstrap",
                        "split": "train", "pr_number": 10 ** 9 + idx})
            idx += 1
    return out


def _stratified_folds(rows: list[dict[str, Any]], k: int = 5, seed: int = 42):
    import random

    rng = random.Random(seed)
    by_class: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_class.setdefault(str(r.get("label") or "").upper(), []).append(r)
    folds: list[list[dict[str, Any]]] = [[] for _ in range(k)]
    for rs in by_class.values():
        shuffled = list(rs)
        rng.shuffle(shuffled)
        for i, r in enumerate(shuffled):
            folds[i % k].append(r)
    return [([r for j, f in enumerate(folds) if j != i for r in f], folds[i]) for i in range(k)]


def _expanding_folds(rows: list[dict[str, Any]]):
    ordered = sorted(rows, key=lambda r: (r.get("created_at") or "", r.get("pr_number") or 0))
    n = len(ordered)
    if n < 20:
        return []
    start, block = int(n * 0.6), max(5, round(n * 0.1))
    folds = []
    for s in range(start, n, block):
        if ordered[s:s + block]:
            folds.append((ordered[:s], ordered[s:s + block]))
    return folds


def _fold_pairs(folds, per_class: int, deg_set: set[str], seed_rows=()):
    """প্রতি fold: train (panel-degenerate বাদ + একই synth recipe) → model, test rows।

    বাংলা: seed_rows fold-train-এও যায় (deploy recipe-এর সাথে CV মিল রাখতে);
    test fold সর্বদা real rows-ই থাকে — তাই CV/সাধারণীকরণ পরিমাপ সৎ থাকে।
    """
    pairs = []
    for tr, te in folds:
        tr = [r for r in tr if not has_degenerate_constituent(r, deg_set)]
        rows_in = tr + list(seed_rows) + (bootstrap_synth_rows(tr, per_class) if per_class > 0 else [])
        pairs.append((train_nb(rows_in), te))
    return pairs


def _pool_metrics(pairs) -> dict[str, Any]:
    total = agree = clear_n = clear_hit = abstain_n = 0
    class_n: dict[str, int] = {}
    class_hit: dict[str, int] = {}
    for model, te in pairs:
        m = evaluate(model, te)
        total += m["n_eval"]; agree += m.get("agree_n", 0)
        clear_n += m.get("clear_n", 0); clear_hit += m.get("clear_hit_n", 0)
        abstain_n += m.get("abstain_n", 0)
        for c, cnt in (m.get("per_class_n") or {}).items():
            class_n[c] = class_n.get(c, 0) + cnt
            rec = (m.get("per_class_recall") or {}).get(c)
            if rec is not None:
                class_hit[c] = class_hit.get(c, 0) + round(rec * cnt)
    return {
        "n": total,
        "agreement": round(agree / total, 4) if total else None,
        "per_class_recall": {c: (round(class_hit.get(c, 0) / class_n[c], 4) if class_n.get(c) else None)
                             for c in sorted(class_n)},
        "per_class_n": dict(sorted(class_n.items())),
        "clear_precision": round(clear_hit / clear_n, 4) if clear_n else None,
        "clear_n": clear_n,
        "abstain_rate": round(abstain_n / total, 4) if total else None,
    }


MARGIN_GRID = (0.20, 0.35, 0.50, 0.65, 0.80, 0.90)


def calibrate_margin(pairs, target_precision: float = 0.90, min_coverage: float = 0.10):
    """OOF (stratified fold) prediction দিয়ে margin threshold নির্বাচন (v12)।

    বাংলা: NB posterior saturate করে (confidence ~95%) বলে fixed 0.20 margin
    প্রায় কখনো abstain করে না (run#8 expanding-window: clear 35/36, precision
    0.74)। Grid-এ সবচেয়ে ছোট threshold যেখানে OOF clear-precision ≥ target
    ও coverage ≥ min — না পেলে None (default 0.20 থাকে, report-এ স্বচ্ছ)।
    """
    grid = []
    chosen = None
    total = sum(len(te) for _m, te in pairs)
    for t in MARGIN_GRID:
        clear_n = clear_hit = 0
        for model, te in pairs:
            mt = {**model, "margin_threshold": t}
            for r in te:
                feats = {**(r.get("features") or {}), "title": r.get("title") or "",
                         "paths": r.get("paths") or []}
                pred = brain.predict_nb(mt, feats)
                if pred.get("tier") == "clear":
                    clear_n += 1
                    if str(r.get("label") or "").upper() == "MERGE":
                        clear_hit += 1
        precision = round(clear_hit / clear_n, 4) if clear_n else None
        coverage = round(clear_n / total, 4) if total else 0.0
        grid.append({"margin": t, "precision": precision, "coverage": coverage, "clear_n": clear_n})
        if (chosen is None and precision is not None and precision >= target_precision
                and coverage >= min_coverage):
            chosen = t
    info = {"target_precision": target_precision, "min_coverage": min_coverage,
            "chosen_margin": chosen, "grid": grid}
    return chosen, info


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
    ap.add_argument("--seeds", default="config/brain_pr_triage_seeds.jsonl",
                    help="train-only curated seed rows (eval/CV-তে কখনো নয়)")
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
    real_train = [r for r in train_rows if r.get("features") and r.get("label") and not r.get("brain_skip")
                  and not has_degenerate_constituent(r, deg_set)]
    # বাংলা (v12): synthetic = real-row bootstrap (hand-template-এর বদলে; <3 real/class-এ template fallback)।
    synth_rows = bootstrap_synth_rows(real_train, args.augment_per_class) if args.augment_per_class > 0 else []
    # বাংলা: curated seeds শুধু train-এ (load_seed_rows split জোর করে train করে) —
    # eval_rows/CV folds real mined rows-এই থাকে, তাই gate honesty অটুট।
    seed_rows = [r for r in load_seed_rows(args.seeds) if r.get("features") and r.get("label")]
    usable = real_train + synth_rows + seed_rows
    skipped_self_labeled = sum(1 for r in filtered_rows if r.get("brain_skip"))
    if len(usable) < 10:
        raise SystemExit(f"trainable rows too few: {len(usable)} (need >=10 with features+label)")
    model = train_nb(usable)
    eval_usable = [r for r in eval_rows if r.get("features") and not r.get("brain_skip")]
    # বাংলা (v12): stratified CV (recipe signal) + expanding-window CV (deployment honesty)
    # + OOF margin calibration — gate metrics calibrated artifact-এর উপরেই মাপা হয়।
    strat_pairs = _fold_pairs(_stratified_folds(real_train), args.augment_per_class, deg_set, seed_rows) \
        if len(real_train) >= 10 else []
    chosen_margin, calib_info = calibrate_margin(strat_pairs)
    if chosen_margin is not None:
        model["margin_threshold"] = chosen_margin
    metrics = evaluate(model, eval_usable)
    cv_block = {
        "stratified": _pool_metrics(strat_pairs),
        "expanding": _pool_metrics(_fold_pairs(
            _expanding_folds(real_train + eval_usable), args.augment_per_class, deg_set, seed_rows)),
    }
    report = {"train_rows": len(usable), "synthetic_train_rows": len(synth_rows),
              "synthetic_bootstrap_rows": sum(1 for r in synth_rows if r.get("synth_origin") == "bootstrap"),
              "synthetic_template_rows": sum(1 for r in synth_rows if r.get("synth_origin") == "template"),
              "seed_train_rows": len(seed_rows),
              "cv": cv_block, "calibration": calib_info,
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
