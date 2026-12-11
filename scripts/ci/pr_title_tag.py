#!/usr/bin/env python3
"""PR-title AI confidence tag (`[AI MERGE 87%]`) — single source of truth.

বাংলা: ai_pr_review.py tag-টি PR title-এ বসায় (admin তালিকা থেকেই রায় দেখেন), কিন্তু squash commit-এ (main-এর
ইতিহাসে) tag যাবে না। Landing step (unified-pipeline.yml) sed দিয়ে ছাঁটত; follower auto-drain `--subject` ছাড়াই
merge করত, তাই GitHub tag-সহ title নিত (#2133: `… [AI MERGE 100%] (#2133)`)। সব merge পথ এখান থেকে নেয়।
"""
from __future__ import annotations

import re

TITLE_TAG = re.compile(r"\s*\[AI (?:MERGE|REVIEW|CHANGES|CLOSE)(?: \d{1,3}%)?\]\s*$")


def strip_tag(title: object) -> str:
    return TITLE_TAG.sub("", str(title or "")).rstrip()


def squash_subject_args(title: object, pr: int) -> list[str]:
    """`gh pr merge`-এর `--subject` (tag ছাড়া, GitHub-এর মতো ` (#N)`-সহ); title না থাকলে [] — GitHub default।"""
    clean = strip_tag(title)
    return ["--subject", f"{clean} (#{int(pr)})"] if clean else []
