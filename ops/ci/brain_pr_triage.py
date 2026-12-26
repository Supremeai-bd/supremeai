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
    return {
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


def predict_pr(meta: dict, files: list[dict], signals: dict,
               secret_hits: list[str], ci: dict | None) -> dict[str, Any]:
    feats = extract_features(meta, files, signals, secret_hits, ci)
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
