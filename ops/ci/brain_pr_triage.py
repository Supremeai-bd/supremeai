#!/usr/bin/env python3
"""Tiny Brain PR-review triage (P0 shadow) — structured-feature prediction, no LLM key.

বাংলা (2026-12-26, TINY-BRAIN-PR-REVIEW-PLAN §5): PR AI review-এ 3rd-party panel-এর
আগে Tiny Brain triage — deterministic signals + file/CI features থেকে ছোট prediction
(`clear|uncertain|risky` + recommendation/value/risk/confidence)। P0-তে prediction
শুধু **shadow**: comment-এ দেখানো হয়, data-marker-এ জমে, Supabase
`pr_review_shadow`-এ (env থাকলে) লেখা হয় — verdict বা gate কোনোটাই বদলায় না।
Panel verdict-ই teacher label; agreement trend-ই brain improvement-এর মাপ।

Classifier v1 = transparent rules (NB/LoRA corpus এলে একই schema-তে বদলাবে)।
Input raw diff নয় — bounded features মাত্র (secret-safe, injection surface নেই)।
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from collections import Counter
from typing import Any

MODEL_VERSION = "brain-pr-triage-rules-v1"
TEST_PATH = re.compile(r"(^|/)(tests?|fixtures?)/|(^|/)test_[^/]*$|_test\.[^/]+$|\.(test|spec)\.[^/]+$")
ADMIN_PATH_PREFIXES = (
    ".github/workflows/", "ops/ci/", "apps/core/security", "apps/core/api/routes/auth",
    "apps/core/api/routes/admin", "infra/supabase/migrations/", "apps/gateway/service/auth",
    "apps/gateway/service/admin", "packages/vscode-extension/",
)
BOT_LOGINS = frozenset({"dependabot[bot]", "app/dependabot", "renovate[bot]", "github-actions[bot]"})
STRICTNESS = {"MERGE": 0, "REVIEW": 1, "CHANGES": 2, "CLOSE": 3}


def extract_features(meta: dict, files: list[dict], signals: dict,
                     secret_hits: list[str], ci: dict | None) -> dict[str, Any]:
    """Bounded features only — never raw diff/title text beyond lengths."""
    names = [str(f.get("filename") or "") for f in files]
    n_files = len(names)
    additions = int(meta.get("additions") or 0)
    deletions = int(meta.get("deletions") or 0)
    test_files = sum(1 for n in names if TEST_PATH.search(n))
    admin_files = sum(1 for n in names if n.startswith(ADMIN_PATH_PREFIXES) or "/auth" in n or "secret" in n.lower())
    author = str((meta.get("user") or {}).get("login") or "")
    denom = max(1, n_files)
    frac_src = sum(1 for n in names if n.startswith(("src/", "apps/")) and not TEST_PATH.search(n)) / denom
    frac_ops_ci = sum(1 for n in names if n.startswith(("ops/", ".github/"))) / denom
    frac_docs = sum(1 for n in names if n.endswith(".md") or n.startswith("docs/")) / denom
    # বাংলা (adoption Part 5): repo-map gap signals — `__init__.py` বাদে duplicate
    # basename filename থেকেই মাপা যায়; sys.path mutation / orphan module content
    # scan লাগে বলে signals থেকে আসে (gap_baseline-এর একই সংজ্ঞা)।
    basenames = Counter(
        n.rsplit("/", 1)[-1] for n in names
        if n.endswith(".py") and not n.endswith("__init__.py")
    )
    dup_basename_count = sum(1 for c in basenames.values() if c > 1)
    sys_path_mutation_count = int(signals.get("sys_path_mutations") or 0)
    new_module_orphan_count = int(signals.get("new_module_orphans") or 0)
    return {
        "author": author,
        "frac_src": round(frac_src, 3),
        "frac_ops_ci": round(frac_ops_ci, 3),
        "frac_docs": round(frac_docs, 3),
        "n_files": n_files,
        "additions": additions,
        "deletions": deletions,
        "churn": additions + deletions,
        "test_ratio": round(test_files / max(1, n_files), 3),
        "admin_path_count": admin_files,
        "workflow_touch": any(n.startswith(".github/workflows/") for n in names),
        "docs_only": bool(names) and all(n.endswith(".md") for n in names),
        "secret_hits": len(secret_hits),
        "secret_test_only": bool(secret_hits) and all(TEST_PATH.search(p) for p in secret_hits),
        "revert_signal": bool(signals.get("restores_older_version") or signals.get("resurrected")),
        "ci_state": (ci or {}).get("state") or "unknown",
        "ci_kind": (ci or {}).get("kind") or "",
        "author_bot": author in BOT_LOGINS or author.endswith("[bot]"),
        "title_len": len(str(meta.get("title") or "")),
        "dup_basename_count": dup_basename_count,
        "sys_path_mutation_count": sys_path_mutation_count,
        "new_module_orphan_count": new_module_orphan_count,
    }


def predict(features: dict[str, Any]) -> dict[str, Any]:
    """Transparent rules v1 → {tier, recommendation, value, security_risk, confidence,
    abstain, reasons[], model_version}। Panel-এর score_overrides-এর সাথে মিলিয়ে
    শুধু কঠোরতর দিকে floor।"""
    value, risk, confidence = 55, 15, 45
    rec = "MERGE"
    reasons: list[str] = []

    def floor(name: str, why: str) -> None:
        nonlocal rec
        if STRICTNESS[name] > STRICTNESS[rec]:
            rec = name
        reasons.append(why)

    def _get(key, default=0):
        value_ = features.get(key, default)
        return default if value_ is None else value_

    churn, n_files = int(_get("churn")), int(_get("n_files"))
    if _get("ci_state", "unknown") == "failed" and _get("ci_kind", "") != "infra":
        floor("CHANGES", "ci_failed_code")
        value -= 15
        confidence += 10
    elif _get("ci_state", "unknown") == "passed":
        value += 10
        confidence += 10
        reasons.append("ci_passed")
    if _get("secret_hits"):
        if _get("secret_test_only", False):
            risk += 15
            reasons.append("secret_hit_test_only")
        else:
            floor("CHANGES", "secret_hit")
            risk += 45
            confidence += 10
    if _get("revert_signal", False):
        floor("REVIEW", "revert_signal")
        value -= 10
        confidence += 15
    if _get("admin_path_count"):
        risk += 8 * min(int(_get("admin_path_count")), 4)
        reasons.append(f"admin_paths_{min(int(features['admin_path_count']), 9)}")
        if _get("admin_path_count") >= 3:
            floor("REVIEW", "admin_paths_many")
        confidence += 5
    # বাংলা (adoption Part 5): architecture-gap signal — duplicate basename /
    # sys.path mutation / orphan module PR-এ risk বাড়ায়, অনেক হলে REVIEW floor।
    gap_total = (int(_get("dup_basename_count")) + int(_get("sys_path_mutation_count"))
                 + int(_get("new_module_orphan_count")))
    if gap_total:
        risk += min(4 * gap_total, 16)
        reasons.append(f"arch_gaps_{min(gap_total, 9)}")
        if gap_total >= 3:
            floor("REVIEW", "arch_gaps_many")
        confidence += 5
    if _get("workflow_touch", False):
        reasons.append("workflow_touch")
    if _get("docs_only", False):
        value = min(value, 42)
        confidence = max(confidence, 65)
        reasons.append("docs_only")
    if n_files == 1 and churn <= 200:
        value += 10
        confidence += 5
        reasons.append("small_focused")
    if _get("test_ratio") >= 0.3:
        value += 8
        confidence += 5
        reasons.append("tests_present")
    elif _get("test_ratio") == 0 and churn > 0 and not _get("docs_only", False):
        value -= 8
        risk += 5
        reasons.append("no_tests")
    if churn > 2000:
        value -= 5
        confidence -= 5
        reasons.append("large_churn")
    if _get("author_bot", False) and churn <= 500:
        value = max(value, 50)
        confidence = max(confidence, 60)
        reasons.append("bot_small_change")
    if _get("title_len", 99) < 12:
        confidence -= 10
        reasons.append("weak_title")

    value = max(0, min(100, value))
    risk = max(0, min(100, risk))
    confidence = max(5, min(95, confidence))
    if risk >= 70:
        floor("CHANGES", "risk_block")
    elif risk >= 40:
        floor("REVIEW", "risk_doubt")
    if value < 40 and rec == "MERGE":
        rec = "REVIEW"

    abstain = confidence < 55 or (_get("ci_state", "unknown") == "unknown" and churn > 1500)
    if abstain:
        tier = "uncertain"
    elif rec in ("CHANGES", "CLOSE") or risk >= 60:
        tier = "risky"
    elif (rec == "MERGE" and confidence >= 60 and _get("ci_state", "unknown") == "passed"
          and not _get("secret_hits") and not _get("revert_signal", False)):
        tier = "clear"
    else:
        tier = "uncertain"
    return {"tier": tier, "recommendation": rec, "value": value, "security_risk": risk,
            "confidence": confidence, "abstain": abstain, "reasons": reasons,
            "model_version": MODEL_VERSION}


def tokenize(text: str) -> list[str]:
    """Title/path text → lowercase word tokens (বাংলা combining marks সহ, stdlib-only)।

    বাংলা: regex \\w combining vowel-sign (া ি ো) ধরতে পারে না বলে শব্দ ভেঙে যায় —
    তাই unicodedata category L/M (letter/mark) দিয়ে manual scan।
    """
    import unicodedata

    tokens: list[str] = []
    current: list[str] = []
    for ch in str(text or "").lower():
        if unicodedata.category(ch)[0] in ("L", "M"):
            current.append(ch)
        elif current:
            if len(current) >= 2:
                tokens.append("".join(current))
            current = []
    if len(current) >= 2:
        tokens.append("".join(current))
    return tokens


def text_tokens(title: str, paths: list[str]) -> list[str]:
    """PR title + changed paths → token list (path segment/extension সহ)।"""
    tokens = tokenize(title)
    for path in paths or []:
        tokens.extend(tokenize(str(path).replace("/", " ").replace(".", " ").replace("_", " ")))
    return tokens


def text_log_scores(text_model: dict[str, Any], features: dict[str, Any]) -> dict[str, float]:
    """Multinomial NB log-likelihood (prior ছাড়া — Gaussian posterior-এর সাথে গুণে মেশে)।"""
    import math

    classes = text_model.get("classes") or []
    vocab: dict[str, list] = text_model.get("vocab") or {}
    totals = text_model.get("totals") or []
    alpha = float(text_model.get("alpha") or 1.0)
    tokens = [t for t in text_tokens(str(features.get("title") or ""),
                                     list(features.get("paths") or [])) if t in vocab]
    scores: dict[str, float] = {}
    for idx, cls in enumerate(classes):
        total = float(totals[idx]) if idx < len(totals) else 0.0
        denom = total + alpha * max(1, len(vocab))
        score = 0.0
        for tok in tokens:
            score += math.log((float(vocab[tok][idx]) + alpha) / denom)
        scores[cls] = score
    return scores


def predict_nb(model: dict[str, Any], features: dict[str, Any]) -> dict[str, Any]:
    """Gaussian NB prediction — ops/ci/train_brain_pr_triage.py-এর artifact চালায়।

    বাংলা: posterior থেকে confidence; value/risk posterior-ভিত্তিক স্কোর।
    Schema rules predict()-এর সাথে একই (tier/recommendation/value/...),
    যাতে shadow logging ও comment rendering অপরিবর্তিত থাকে।
    """
    import math

    scores = nb_log_scores(model, features)
    if not scores:
        return predict(features)
    peak = max(scores.values())
    temperature = float(model.get("temperature") or 1.0) or 1.0
    weights = {c: math.exp(min((v - peak) / temperature, 0.0)) for c, v in scores.items()}
    denom = sum(weights.values()) or 1.0
    posterior = {c: w / denom for c, w in weights.items()}
    text_model = model.get("text_nb")
    if text_model and (features.get("title") or features.get("paths")):
        # বাংলা (hybrid): Gaussian structured posterior × text-token posterior
        # (product of experts) — title/path semantics structured ceiling ভাঙে,
        # pure-stdlib, <5ms, অতিরিক্ত memory শূন্য।
        t_scores = text_log_scores(text_model, features)
        if t_scores:
            t_peak = max(t_scores.values())
            t_weights = {c: math.exp(min(v - t_peak, 0.0)) for c, v in t_scores.items()}
            t_denom = sum(t_weights.values()) or 1.0
            text_weight = float(model.get("text_weight") or 0.5)
            combined = {c: posterior.get(c, 0.0)
                        * ((t_weights.get(c, 0.0) / t_denom) ** text_weight)
                        for c in posterior}
            c_total = sum(combined.values())
            if c_total > 0:
                posterior = {c: v / c_total for c, v in combined.items()}
    rec = max(posterior, key=posterior.get)
    confidence = int(round(100 * posterior[rec]))
    value = int(round(100 * (posterior.get("MERGE", 0.0) + 0.5 * posterior.get("REVIEW", 0.0))))
    risk = int(round(100 * (posterior.get("CLOSE", 0.0) + 0.5 * posterior.get("CHANGES", 0.0))))
    ranked = sorted(posterior.values(), reverse=True)
    margin = (ranked[0] - ranked[1]) if len(ranked) > 1 else 1.0
    reasons = ["nb_model"]
    if features.get("secret_hits"):
        reasons.append("secret_hit")
    if features.get("ci_state") == "failed":
        reasons.append("ci_failed_code")
    if features.get("revert_signal"):
        reasons.append("revert_signal")
    # বাংলা: posterior margin ছোট হলে top class অনিশ্চিত — abstain (panel-এ যাবে)।
    # NB posterior প্রায়ই overconfident হয়; margin-ই calibration-এর সহজ সংশোধন।
    margin_threshold = float(model.get("margin_threshold") or 0.20)
    abstain = confidence < 55 or margin < margin_threshold
    if abstain:
        tier = "uncertain"
    elif rec in ("CHANGES", "CLOSE") or risk >= 60:
        tier = "risky"
    elif rec == "MERGE" and confidence >= 65 and margin >= max(margin_threshold, 0.25) \
            and not features.get("secret_hits") and not features.get("revert_signal"):
        tier = "clear"
    else:
        tier = "uncertain"
    return {"tier": tier, "recommendation": rec, "value": value, "security_risk": risk,
            "confidence": max(5, min(95, confidence)), "abstain": abstain, "reasons": reasons,
            "model_version": model.get("version") or "brain-pr-triage-nb"}


LOG_FEATURES = frozenset({"n_files", "additions", "deletions", "churn",
                          "admin_path_count", "secret_hits", "title_len",
                          "dup_basename_count", "sys_path_mutation_count",
                          "new_module_orphan_count"})


def inject_author(author_stats: dict[str, Any], author_prior: float | None,
                  features: dict[str, Any]) -> dict[str, Any]:
    """author_merge_rate inject — stats/prior না থাকলে features অপরিবর্তিত।"""
    if not author_stats and author_prior is None:
        return features
    return {**features,
            "author_merge_rate": float(author_stats.get(str(features.get("author") or ""),
                                                        author_prior or 0.5))}


def nb_log_scores(model: dict[str, Any], features: dict[str, Any]) -> dict[str, float]:
    """Class-wise Gaussian log-likelihood + log-prior (temperature ছাড়া raw score)।

    বাংলা: author_merge_rate model-এর author_stats থেকে inject হয় (train-period
    stats; অজানা author-এ prior) — trainer-ও একই পথে calibration করে।
    """
    import math

    feats = inject_author(model.get("author_stats") or {}, model.get("author_prior"), features)
    names = model.get("features") or []
    x = vectorize(feats, names)
    scores: dict[str, float] = {}
    for cls in model.get("classes") or []:
        stats = (model.get("params") or {}).get(cls) or {}
        means, variances = stats.get("mean") or [], stats.get("var") or []
        total = float(stats.get("log_prior") or 0.0)
        for xi, mu, var in zip(x, means, variances):
            var = max(float(var), 1e-6)
            total += -0.5 * math.log(2 * math.pi * var) - ((xi - mu) ** 2) / (2 * var)
        scores[cls] = total
    return scores


def vectorize(features: dict[str, Any], names: list[str]) -> list[float]:
    """Feature dict → fixed-order numeric vector (trainer-এর সাথে একই contract)।

    বাংলা: skewed count features log1p-এ — Gaussian NB-এর normality ধারণা
    churn/additions-এর মতো heavy-tail বণ্টনে ভাঙে; log Gaussianity বাড়ায়
    (dataset v1 eval-এ agreement 26% হওয়ার অন্যতম কারণ)।
    """
    import math

    ci_ordinal = {"passed": 1.0, "failed": -1.0}
    out: list[float] = []
    for name in names:
        if name == "ci_state_ord":
            out.append(ci_ordinal.get(str(features.get("ci_state") or "unknown"), 0.0))
        elif name == "ci_failed":
            out.append(1.0 if features.get("ci_state") == "failed" else 0.0)
        else:
            value = features.get(name, 0)
            numeric = float(value) if isinstance(value, (int, float)) else (1.0 if value else 0.0)
            out.append(math.log1p(max(0.0, numeric)) if name in LOG_FEATURES else numeric)
    return out


def load_nb_model(path: str) -> dict[str, Any] | None:
    try:
        with open(path, encoding="utf-8") as fh:
            model = json.load(fh)
        return model if isinstance(model, dict) and model.get("classes") else None
    except Exception:
        return None


def predict_pr(meta: dict, files: list[dict], signals: dict,
               secret_hits: list[str], ci: dict | None) -> dict[str, Any]:
    feats = extract_features(meta, files, signals, secret_hits, ci)
    pred = predict(feats)
    # বাংলা: NB model env-দিয়ে সক্রিয় হলে (P2 gate পাসের পর artifact commit হলে)
    # prediction NB থেকে; কোনো ত্রুটিতে rules-এ fallback — behavior কখনো ভাঙে না।
    model_path = (os.environ.get("BRAIN_TRIAGE_NB_MODEL") or "").strip()
    if model_path:
        model = load_nb_model(model_path)
        if model:
            try:
                text_feats = {**feats, "title": str(meta.get("title") or ""),
                              "paths": [str(f.get("filename") or "") for f in files]}
                pred = predict_nb(model, text_feats)
            except Exception:
                pred = predict(feats)
    pred["features"] = feats
    return pred


def record_shadow(prediction: dict[str, Any], *, repo: str, pr_number: int, head_sha: str,
                  diff_fp: str, panel_recommendation: str | None,
                  panel_value: int | None) -> bool:
    """Best-effort Supabase row (shadow telemetry). Env absent → False, কখনো raise নয়।

    বাংলা: brain service-এর `record_shadow_comparison`-এর একই pattern —
    SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY থাকলেই POST /rest/v1/pr_review_shadow।
    Table না থাকলে (migration apply হয়নি) fail-open False।
    """
    url = (os.environ.get("SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        return False
    agree = None
    if panel_recommendation:
        agree = panel_recommendation == prediction.get("recommendation")
    row = {
        "repo": repo, "pr_number": pr_number, "head_sha": head_sha[:40], "diff_fp": diff_fp,
        "brain_tier": prediction.get("tier"), "brain_recommendation": prediction.get("recommendation"),
        "brain_value": prediction.get("value"), "brain_risk": prediction.get("security_risk"),
        "brain_confidence": prediction.get("confidence"), "brain_abstain": bool(prediction.get("abstain")),
        "brain_reasons": prediction.get("reasons") or [],
        "panel_recommendation": panel_recommendation, "panel_value": panel_value,
        "agree": agree, "model_version": prediction.get("model_version") or MODEL_VERSION,
    }
    req = urllib.request.Request(
        f"{url}/rest/v1/pr_review_shadow", data=json.dumps(row).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "apikey": key,
                 "Authorization": f"Bearer {key}", "Prefer": "return=minimal"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # nosec B310 - owner-configured Supabase URL
            return 200 <= resp.status < 300
    except Exception:
        return False
