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
    from . import ai_semantic_pr_verifier as verifier
    from . import brain_pr_triage as brain_triage
except ImportError:
    import ai_semantic_pr_verifier as verifier  # type: ignore[no-redef]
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


def outcome_of(pr_item: dict[str, Any]) -> str:
    """GitHub PR ফলাফল থেকে weak outcome label — merged / closed / open।"""
    if pr_item.get("merged_at"):
        return "merged"
    return "closed" if pr_item.get("state") == "closed" else "open"


def row_from_payload(repo: str, pr_number: int, created_at: str,
                     payload: dict[str, Any], outcome: str = "open") -> dict[str, Any] | None:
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
        "outcome": outcome,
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
    outcome_counts: dict[str, int] = {}
    for r in ordered:
        label_counts[r["label"]] = label_counts.get(r["label"], 0) + 1
        outcome_counts[r.get("outcome") or "open"] = outcome_counts.get(r.get("outcome") or "open", 0) + 1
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
            "outcome_counts": outcome_counts,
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


MAX_DIFF_CHARS = 262144


def _get_text(url: str, token: str) -> str:
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github.diff",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "brain-pr-review-miner"})
    with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - api.github.com fixed host
        return resp.read().decode("utf-8", errors="ignore")


def scan_diff_leaks(diff_text: str) -> list[str]:
    """Diff-এর added line-এ secret pattern — ফাইলের path তালিকা (ai_pr_review-এর একই পদ্ধতি)।"""
    leak_paths: list[str] = []
    current = ""
    for line in (diff_text or "")[:MAX_DIFF_CHARS].splitlines():
        if line.startswith("diff --git "):
            current = line.split(" b/")[-1].strip()
        elif current and current not in leak_paths and line.startswith("+") \
                and not line.startswith("+++") and verifier.scan_regex_secrets(line):
            leak_paths.append(current)
    return leak_paths


def enrich_features(repo: str, pr_number: int, row: dict[str, Any], token: str,
                    get_json: Callable[[str, str], Any],
                    get_text: Callable[[str, str], str] = _get_text) -> dict[str, Any]:
    """প্রাক-P0 ঐতিহাসিক row-তে features নেই — PR meta+files+diff fetch করে computed features বসায়।

    বাংলা: payload-এর brain.features থাকলে (P0+) সেটাই যথেষ্ট; না থাকলে
    /pulls/{n} + /pulls/{n}/files থেকে extract_features, আর diff থেকে
    secret scan (v2) — CI state payload-এর ci string থেকে। Revert সংকেত
    ঐতিহাসিকভাবে এখনো নেই (git history লাগে) — সীমাবদ্ধতা বহাল।
    """
    meta = get_json(f"https://api.github.com/repos/{repo}/pulls/{pr_number}", token)
    files = get_json(f"https://api.github.com/repos/{repo}/pulls/{pr_number}/files?per_page=100", token)
    title = str((meta or {}).get("title") or "")
    paths = [str(f.get("filename") or "") for f in (files or [])][:100]
    if row.get("features"):
        # বাংলা (P0+ payload): live features সংরক্ষণ, শুধু title/paths যোগ (Stage-1 text NB-এর জন্য)।
        return {**row, "title": title, "paths": paths, "enriched": True}
    try:
        diff_text = get_text(f"https://api.github.com/repos/{repo}/pulls/{pr_number}", token)
    except Exception:
        diff_text = ""
    leak_paths = scan_diff_leaks(diff_text)
    ci = {"state": row.get("ci") or "unknown", "kind": ""}
    feats = brain_triage.extract_features(meta or {}, files or [], {}, leak_paths, ci)
    return {**row, "features": feats, "title": title, "paths": paths, "enriched": True}


def fetch_rows(repo: str, token: str, max_prs: int = 600,
               get_json: Callable[[str, str], Any] = _get_json,
               get_text: Callable[[str, str], str] = _get_text) -> list[dict[str, Any]]:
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
                    row = row_from_payload(repo, int(pr["number"]), cm.get("created_at") or "",
                                           payload, outcome_of(pr))
                    if row:
                        pr_rows.append(row)
            # বাংলা: features বা title-বিহীন row থাকলে প্রতি PR-এ একবার meta+files fetch
            if pr_rows and any(not r.get("features") or not r.get("title") for r in pr_rows):
                try:
                    enriched = [r if r.get("features") and r.get("title") else
                                enrich_features(repo, int(pr["number"]), r, token, get_json, get_text)
                                for r in pr_rows]
                except Exception:
                    enriched = pr_rows  # fail-open: enrichment ব্যর্থ হলেও dataset তৈরি হয়
                pr_rows = enriched
            rows.extend(pr_rows)
        page += 1
    return rows


def failure_rows(dataset: dict[str, Any]) -> list[dict[str, Any]]:
    """Brain prediction ≠ teacher label হলে failure-trace (audit §2/§13)।

    বাংলা: আগে failure_traces.jsonl শূন্য ছিল — ভুল থেকে শেখার উপাদানই ছিল না।
    এখন miner প্রতিটি brain-disagree row আলাদা sidecar-এ লেখে (distill-এর
    negative-example উৎস হতে পারে; consent/provenance সহ)।
    """
    out: list[dict[str, Any]] = []
    for split in ("train", "eval"):
        for r in dataset.get(split) or []:
            brain = r.get("brain") or {}
            pred = str(brain.get("recommendation") or "").upper()
            label = str(r.get("label") or "").upper()
            if pred and label and pred != label:
                out.append({"pr_number": r.get("pr_number"), "repo": r.get("repo"),
                            "label": label, "brain_prediction": pred,
                            "teacher_model": r.get("model"), "split": split,
                            "failure_kind": "brain_disagree",
                            "title": str(r.get("title") or "")[:120],
                            "provenance": "pr_review_miner:brain_disagree"})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", default="Supremeai-bd/supremeai")
    ap.add_argument("--out", default="pr_review_dataset.jsonl")
    ap.add_argument("--summary", default="pr_review_dataset.summary.json")
    ap.add_argument("--failures-out", default="",
                    help="Brain-disagree rows-এর failure-trace sidecar (খালি = লিখবে না)")
    ap.add_argument("--max-prs", type=int, default=600)
    ap.add_argument("--eval-fraction", type=float, default=0.2)
    args = ap.parse_args(argv)
    token = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if not token:
        raise SystemExit("GH_TOKEN/GITHUB_TOKEN আবশ্যক (dataset mining-এর জন্য GitHub token দিন)")
    dataset = build_dataset(fetch_rows(args.repo, token, args.max_prs), args.eval_fraction)
    failures = failure_rows(dataset)
    dataset["summary"]["failure_rows"] = len(failures)
    if args.failures_out:
        with open(args.failures_out, "w", encoding="utf-8") as fh:
            for row in failures:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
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
