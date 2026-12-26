#!/usr/bin/env python3
"""Mine historical AI PR-review verdicts into a Tiny Brain triage dataset (P1).

বাংলা (2026-12-26, TINY-BRAIN-PR-REVIEW-PLAN §6): প্রতিটি AI review comment-এর
data-marker (base64 JSON: diff_fp/ci/review/model/final/head/brain) ইতিহাসের
teacher label বহন করে। এই miner PR comments থেকে payload তুলে bounded JSONL
dataset বানায় — raw diff/prompt কখনো নয়, শুধু features + brain prediction
(থাকলে) + panel final verdict। Time-split (created_at) দিয়ে train/eval আলাদা,
যাতে ভবিষ্যতের PR-এ মাপা যায় (leakage নয়)।

Usage:
  GH_TOKEN=... python ops/ci/mine_pr_review_dataset.py \
      --repo Supremeai-bd/supremeai --out dataset.jsonl --summary summary.json
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable

try:  # বাংলা: package ও script দুইভাবেই import (ai_pr_review-এর একই dual-mode pattern)
    from . import brain_pr_triage as brain_triage
except ImportError:
    import brain_pr_triage as brain_triage  # type: ignore[no-redef]

MARKER = re.compile(r"ai-pr-review-data:([A-Za-z0-9+/=]{16,})")


def extract_payload(body: str) -> dict[str, Any] | None:
    """Comment body থেকে data-marker payload; না পেলে/ভাঙা হলে None।"""
    m = MARKER.search(body or "")
    if not m:
        return None
    try:
        raw = base64.b64decode(m.group(1), validate=False)
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def row_from_payload(repo: str, pr_number: int, created_at: str,
                     payload: dict[str, Any]) -> dict[str, Any] | None:
    final = payload.get("final") or {}
    review = payload.get("review") or {}
    recommendation = str(final.get("recommendation") or review.get("recommendation") or "").upper()
    if not recommendation:
        return None
    brain = payload.get("brain") or None
    return {
        "repo": repo,
        "pr_number": pr_number,
        "created_at": created_at,
        "head": payload.get("head") or "",
        "diff_fp": payload.get("diff") or "",
        "ci": payload.get("ci") or "unknown",
        "model": payload.get("model") or "",
        "label": recommendation,
        "panel_value": final.get("value", review.get("value")),
        "panel_risk": final.get("security_risk", review.get("security_risk")),
        "panel_review": review.get("recommendation"),
        "brain_skip": bool(payload.get("brain_skip")),
        "brain": brain,  # P0 থেকে: {tier,recommendation,value,security_risk,confidence,features,...}
        "features": (brain or {}).get("features") or {},
    }


def dedupe(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """একই (repo, pr, head) একাধিক comment থাকলে সর্বশেষটি রাখে।"""
    best: dict[tuple, dict[str, Any]] = {}
    for row in sorted(rows, key=lambda r: r.get("created_at") or ""):
        best[(row["repo"], row["pr_number"], row.get("head") or row.get("diff_fp"))] = row
    return [best[k] for k in sorted(best, key=lambda k: (k[0], k[1]))]


def build_dataset(rows: list[dict[str, Any]], eval_fraction: float = 0.2) -> dict[str, Any]:
    """Time-split: শেষ eval_fraction অংশ eval, বাকি train। Pure function (testable)।"""
    rows = dedupe(rows)
    ordered = sorted(rows, key=lambda r: (r.get("created_at") or "", r["pr_number"]))
    cut = int(round(len(ordered) * (1 - eval_fraction))) if ordered else 0
    train, eval_rows = ordered[:cut], ordered[cut:]
    label_counts: dict[str, int] = {}
    for r in ordered:
        label_counts[r["label"]] = label_counts.get(r["label"], 0) + 1
    brain_rows = [r for r in ordered if r.get("brain")]
    agree = sum(1 for r in brain_rows
                if str((r["brain"] or {}).get("recommendation") or "").upper() == r["label"])
    return {
        "train": train,
        "eval": eval_rows,
        "summary": {
            "total": len(ordered),
            "train": len(train),
            "eval": len(eval_rows),
            "label_counts": label_counts,
            "with_brain_prediction": len(brain_rows),
            "brain_agree": agree,
            "brain_agree_rate": round(agree / len(brain_rows), 4) if brain_rows else None,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
    }


# --- network layer (thin; GH_TOKEN আবশ্যক) -----------------------------------

def _get_json(url: str, token: str) -> Any:
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "brain-pr-review-miner"})
    with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - api.github.com fixed host
        return json.loads(resp.read().decode("utf-8"))


def enrich_features(repo: str, pr_number: int, row: dict[str, Any], token: str,
                    get_json: Callable[[str, str], Any]) -> dict[str, Any]:
    """প্রাক-P0 ঐতিহাসিক row-তে features নেই — PR meta+files fetch করে computed features বসায়।

    বাংলা: payload-এর brain.features থাকলে (P0+) সেটাই যথেষ্ট; না থাকলে
    /pulls/{n} + /pulls/{n}/files থেকে extract_features চালাই (CI state payload-এর
    ci string থেকে; secret_hits ঐতিহাসিকভাবে নেই বলে 0 — সীমাবদ্ধতা dataset-এ স্পষ্ট)।
    """
    meta = get_json(f"https://api.github.com/repos/{repo}/pulls/{pr_number}", token)
    files = get_json(f"https://api.github.com/repos/{repo}/pulls/{pr_number}/files?per_page=100", token)
    ci = {"state": row.get("ci") or "unknown", "kind": ""}
    feats = brain_triage.extract_features(meta or {}, files or [], {}, [], ci)
    return {**row, "features": feats, "enriched": True}


def fetch_rows(repo: str, token: str, max_prs: int = 300,
               get_json: Callable[[str, str], Any] = _get_json) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    page = 1
    seen_prs = 0
    while seen_prs < max_prs:
        prs = get_json(f"https://api.github.com/repos/{repo}/pulls?state=all&per_page=100&page={page}", token)
        if not prs:
            break
        for pr in prs:
            if seen_prs >= max_prs:
                break
            seen_prs += 1
            comments = get_json(
                f"https://api.github.com/repos/{repo}/issues/{pr['number']}/comments?per_page=100", token)
            pr_rows: list[dict[str, Any]] = []
            for cm in comments:
                payload = extract_payload(cm.get("body") or "")
                if payload:
                    row = row_from_payload(repo, int(pr["number"]), cm.get("created_at") or "", payload)
                    if row:
                        pr_rows.append(row)
            # বাংলা: features-বিহীন row থাকলে প্রতি PR-এ একবার meta+files fetch
            if pr_rows and any(not r.get("features") for r in pr_rows):
                try:
                    enriched = [r if r.get("features") else
                                enrich_features(repo, int(pr["number"]), r, token, get_json)
                                for r in pr_rows]
                except Exception:
                    enriched = pr_rows  # fail-open: enrichment ব্যর্থ হলেও dataset তৈরি হয়
                pr_rows = enriched
            rows.extend(pr_rows)
        page += 1
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", default="Supremeai-bd/supremeai")
    ap.add_argument("--out", default="pr_review_dataset.jsonl")
    ap.add_argument("--summary", default="pr_review_dataset.summary.json")
    ap.add_argument("--max-prs", type=int, default=300)
    ap.add_argument("--eval-fraction", type=float, default=0.2)
    args = ap.parse_args(argv)
    token = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if not token:
        raise SystemExit("GH_TOKEN/GITHUB_TOKEN আবশ্যক (dataset mining-এর জন্য GitHub token দিন)")
    dataset = build_dataset(fetch_rows(args.repo, token, args.max_prs), args.eval_fraction)
    with open(args.out, "w", encoding="utf-8") as fh:
        for split in ("train", "eval"):
            for row in dataset[split]:
                fh.write(json.dumps({**row, "split": split}, ensure_ascii=False) + "\n")
    with open(args.summary, "w", encoding="utf-8") as fh:
        json.dump(dataset["summary"], fh, ensure_ascii=False, indent=2)
    print(json.dumps(dataset["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
