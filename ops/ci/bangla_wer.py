#!/usr/bin/env python3
"""Bangla/Banglish STT WER মাপ (audit §10): ref/hyp জোড়ায় word-error-rate।

Input: --pairs jsonl (প্রতি লাইনে {"ref": "...", "hyp": "..."}) অথবা
--ref/--hyp aligned plain-text ফাইল (প্রতি লাইনে একটি করে বাক্য)।
Tokenize: lowercase + প্রান্তিক বিরামচিহ্ন সরানো। কোনো ML dependency নেই।

ব্যবহার: python3 ops/ci/bangla_wer.py --pairs bn_stt_pairs.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def tokens(text: str) -> list[str]:
    out = []
    for tok in str(text or "").lower().split():
        cleaned = tok.strip(".,!?;:\"'()[]{}")
        if cleaned:
            out.append(cleaned)
    return out


def edit_distance(a: list[str], b: list[str]) -> int:
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def wer(ref: str, hyp: str) -> float:
    ref_toks = tokens(ref)
    if not ref_toks:
        return 0.0 if not tokens(hyp) else 1.0
    return edit_distance(ref_toks, tokens(hyp)) / len(ref_toks)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pairs", default="", help="jsonl with ref/hyp per line")
    ap.add_argument("--ref", default="", help="reference text (one sentence per line)")
    ap.add_argument("--hyp", default="", help="hypothesis text (aligned lines)")
    args = ap.parse_args(argv)
    pairs: list[tuple[str, str]] = []
    if args.pairs:
        for line in Path(args.pairs).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                row = json.loads(line)
                pairs.append((str(row.get("ref") or ""), str(row.get("hyp") or "")))
    elif args.ref and args.hyp:
        refs = Path(args.ref).read_text(encoding="utf-8").splitlines()
        hyps = Path(args.hyp).read_text(encoding="utf-8").splitlines()
        pairs = list(zip(refs, hyps))
    else:
        print("--pairs অথবা --ref+--hyp দাও", file=sys.stderr)
        return 2
    if not pairs:
        print("কোনো জোড়া পাওয়া যায়নি", file=sys.stderr)
        return 2
    scores = [wer(r, h) for r, h in pairs]
    mean_wer = sum(scores) / len(scores)
    print(json.dumps({"n": len(scores), "mean_wer": round(mean_wer, 4),
                      "max_wer": round(max(scores), 4)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
