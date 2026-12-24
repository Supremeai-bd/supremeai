#!/usr/bin/env python3
"""E4-A Teacher Trace Generator — uses SUPREMEAI_API_KEY_TRAIN via SupremeAI Gateway.

# বাংলা মন্তব্য (#2596 E4-A): সব 3rd-party LLM (Gemini/Groq/OpenRouter/Kilo) আমাদের
# SupremeAI Gateway-এর মাধ্যমে teacher হিসেবে Tiny AI Brain-এর জন্য verified JSON plan trace
# তৈরি করে। কোনো 3rd-party provider key লাগে না — শুধু `SUPREMEAI_API_KEY_TRAIN` (বা
# `SUPREMEAI_API_KEY_TINY_BRAIN` / `SUPREMEAI_API_KEY`) ব্যবহার করে।
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = Path(__file__).resolve().parent / "teacher_traces.jsonl"

TEACHER_SYSTEM_PROMPT = (
    "You are a senior planning teacher generating training traces for SupremeAI Tiny Brain. "
    "Given a user goal (Bangla, Banglish, or English), reply ONLY with a valid JSON object "
    'with exactly two keys: "strategy_key" (short snake/colon identifier, e.g. "ops:health_check" '
    'or "banglish:intent") and "strategy_steps" (list of 1-5 concise bounded step identifiers). '
    "No markdown fences, no prose."
)

DEFAULT_GOALS: tuple[str, ...] = (
    "লাইভ সার্ভিসের health চেক করে সারাংশ দাও",
    "PR-এ CI fail হলে root cause বের করার প্ল্যান বানাও",
    "ajke latest AI news search kore Bangla summary dao",
    "database migration apply korar age safety checklist dao",
    "find memory leak in frontend React dashboard",
)


def resolve_gateway_base_url() -> str:
    """Resolve SupremeAI Gateway origin dynamically (env override -> service_registry.yaml)."""
    env_url = (os.environ.get("SUPREMEAI_GATEWAY_URL") or "").strip().rstrip("/")
    if env_url:
        return env_url
    ci_dir = str(REPO_ROOT / "ops" / "ci")
    if ci_dir not in sys.path:
        sys.path.insert(0, ci_dir)
    try:
        from repo_paths import service_endpoint  # noqa: PLC0415

        health = service_endpoint("core") or ""
        parts = urlsplit(health)
        if parts.scheme and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    except ValueError as exc:
        print(f"WARN: ignoring unparseable gateway URL ({exc})", file=sys.stderr)
    return ""


def resolve_train_api_key() -> str:
    """Resolve typed SUPREMEAI_API_KEY (train -> tiny-brain -> unified/default)."""
    for name in (
        "SUPREMEAI_API_KEY_TRAIN",
        "SUPREMEAI_API_KEY_TINY_BRAIN",
        "SUPREMEAI_API_KEY_UNIFIED",
        "SUPREMEAI_API_KEY",
    ):
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    return ""


def parse_teacher_plan(raw_text: str) -> dict[str, Any] | None:
    """Strictly validate teacher JSON output: {strategy_key: str, strategy_steps: list[str]}."""
    text = (raw_text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start : end + 1])
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    skey = obj.get("strategy_key")
    steps = obj.get("strategy_steps")
    if not isinstance(skey, str) or not skey.strip() or len(skey) > 80:
        return None
    if (
        not isinstance(steps, list)
        or not (1 <= len(steps) <= 8)
        or not all(isinstance(s, str) and s.strip() for s in steps)
    ):
        return None
    return {
        "strategy_key": skey.strip(),
        "strategy_steps": [s.strip() for s in steps],
    }


def make_trace_record(goal: str, plan: dict[str, Any], *, model: str, context: str = "") -> dict[str, Any]:
    digest = hashlib.sha256(f"{goal.strip()}\n{context.strip()}".encode("utf-8")).hexdigest()[:12]
    rec: dict[str, Any] = {
        "trace_id": f"teacher:{digest}",
        "goal": goal.strip(),
        "strategy_key": plan["strategy_key"],
        "strategy_steps": plan["strategy_steps"],
        "source_kind": "route",
        "outcome": "success",
        "provenance": f"gateway_teacher:{model}",
    }
    if context.strip():
        rec["context"] = context.strip()
    return rec


def call_gateway_teacher(
    goal: str,
    *,
    base_url: str,
    api_key: str,
    model: str = "auto",
    context: str = "",
    timeout: int = 30,
) -> dict[str, Any] | None:
    url = f"{base_url.rstrip('/')}/v1/chat/completions"
    user_content = f"{goal.strip()}\n\nContext:\n{context.strip()}" if context.strip() else goal.strip()
    payload = {
        "model": model,
        "temperature": 0.1,
        "max_tokens": 256,
        "messages": [
            {"role": "system", "content": TEACHER_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "X-SupremeAI-Key": api_key,
            "Content-Type": "application/json",
            "User-Agent": "supremeai-tiny-brain-distill/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    return parse_teacher_plan(content)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate verified Tiny Brain teacher traces via SupremeAI Gateway.")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--model", default="auto", help="Gateway model alias (default: auto)")
    ap.add_argument("--goal", action="append", default=[], help="Custom goal(s); defaults to built-in seed goals")
    ap.add_argument("--context", default="", help="Optional context string (matches HF Space /route {prompt, context})")
    ap.add_argument("--dry-run", action="store_true", help="Print resolved config without calling Gateway")
    args = ap.parse_args(argv)

    base_url = resolve_gateway_base_url()
    api_key = resolve_train_api_key()
    goals = tuple(args.goal) if args.goal else DEFAULT_GOALS

    if args.dry_run:
        print(f"DRY-RUN: gateway={base_url or '(unset)'} key_present={bool(api_key)} model={args.model} goals={len(goals)}")
        return 0

    if not base_url or not api_key:
        print("ERROR: missing SUPREMEAI_GATEWAY_URL (or registry core origin) or SUPREMEAI_API_KEY_TRAIN.", file=sys.stderr)
        return 2

    existing_ids: set[str] = set()
    if args.out.exists():
        for line in args.out.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    existing_ids.add(json.loads(line).get("trace_id", ""))
                except ValueError:
                    pass

    written = 0
    with args.out.open("a", encoding="utf-8") as fh:
        for goal in goals:
            try:
                plan = call_gateway_teacher(goal, base_url=base_url, api_key=api_key, model=args.model, context=args.context)
            except Exception as exc:
                print(f"WARN: teacher call failed for goal ({exc}); skipping.")
                continue
            if not plan:
                print("WARN: teacher returned invalid JSON plan; skipping.")
                continue
            rec = make_trace_record(goal, plan, model=args.model, context=args.context)
            if rec["trace_id"] in existing_ids:
                continue
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            existing_ids.add(rec["trace_id"])
            written += 1

    print(f"Wrote {written} verified teacher trace(s) to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
