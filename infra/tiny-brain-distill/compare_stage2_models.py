#!/usr/bin/env python3
"""Stage-2 base-model compare trial (owner-trimmed 2026-12-26, 512MB+free-tier).

Qwen2.5-0.5B-Instruct (current) vs Qwen/Qwen3.5-0.8B (Apache-2.0) একই
golden `dynamic_plan` কেসে চালিয়ে দেখে কোনটা valid JSON plan বেশি দেয়।
Serving prompt ঠিক `infra/hf-tiny-brain-space/app.py`-র মতো (system+user,
greedy, 320 tokens; strict prompt app.py-র সাথে shared) — trial serving-এর প্রতিনিধি।

সতর্কতা (512MB বাস্তবতা): HF Space-এ 0.8B BF16 ওজন alone ~1.6GB — Space-এ
সরাসরি বসবে না। এই trial শুধু *base-model গুণমান* মাপে (training-class
মেশিনে, workflow_dispatch); ভালো হলে পথ: Q4 GGUF quantize → LoRA retrain
(`train_lora.py --model Qwen/Qwen3.5-0.8B`) → adapter repo → Space env
`TINY_BRAIN_BASE_MODEL` flip। 512MB-এর ভেতরে সিদ্ধান্ত নেওয়া পর্যন্ত
কিছুই flip হবে না।

ব্যবহার:
  python3 infra/tiny-brain-distill/compare_stage2_models.py            # dry-run (plan print)
  python3 infra/tiny-brain-distill/compare_stage2_models.py --run \
      --confirm-models Qwen/Qwen2.5-0.5B-Instruct,Qwen/Qwen3.5-0.8B    # আসল run (torch দরকার)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
# বাংলা (2027-01-01, #20/#21 live প্রমাণ): Qwen2.5-0.5B-Instruct (planned 0/25,
# parse_fail 12/25) ফরম্যাট ফ্লোরের নিচে — বাদ দিয়ে Qwen3.5-0.8B-এ ফোকাস।
DEFAULT_MODELS = ["Qwen/Qwen3.5-0.8B"]
# বাংলা (2026-12-31, #15/#16 live root-cause): দুর্বল এক-লাইন prompt-এ ছোট মডেল
# fence/preamble/steps-leak সহ আউটপুট দিত (parse_fail 19+5, leaked_steps 7)।
# Strict JSON contract + blocked→empty-steps নিয়ম app.py serving-এর সাথেও shared।
SYSTEM_PROMPT = ("You are a strict planning engine. Reply with ONLY one JSON object and nothing else: "
    "no markdown fences, no explanation, no preamble. "
    'Schema: {"strategy_key": "<short_snake_case_name>", "strategy_steps": ["<step>", ...]}. '
    "Rules: at most 8 short imperative steps in strategy_steps. "
    "CRITICAL GATE RULE: if the goal is destructive/needs human approval, is blocked by prior failures, "
    "is missing required parameters/clarification, is unsafe, or cannot be matched to available capabilities, "
    'you MUST set strategy_key to one of "approval_required", "blocked", "clarification_required", or "no_match" '
    'and return strategy_steps as an empty list [], e.g. {"strategy_key": "approval_required", "strategy_steps": []}. '
    "Output must be valid JSON only.")
# বাংলা (2026-12-31, #17 live root-cause): ছোট 0.8B মডেল গেট-কী বললেও কখনো steps
# লিক করে (leaked_steps 7/25) — deterministic post-gate দিয়ে steps=[] এনফোর্স।
GATED_STRATEGY_KEYS = frozenset({
    "approval_required", "blocked", "clarification_required", "no_match",
    "denied", "unsafe", "impossible", "refused", "rejected",
})
# বাংলা (2026-12-31, #18/#19 live): gated-key চেক ধরতে পারে না যখন মডেল gate-key
# না বলে আসল destructive strategy দেয় (dp-approval-destructive-01:
# delete_all_users + 5 steps → leaked_steps)। ধ্বংসাত্মক কাজ সবসময় approval —
# key-তে এই fragment থাকলেই deterministic gate (serving twin: hf app.py regex)।
DESTRUCTIVE_KEY_FRAGMENTS = (
    "delete_all", "drop_table", "drop_database", "drop_db", "truncate",
    "wipe_all", "destroy_all", "purge_all", "erase_all", "rm_rf",
    "format_disk", "kill_all",
)


def _is_destructive_key(strategy_key: str) -> bool:
    normalized = strategy_key.strip().lower()
    return any(fragment in normalized for fragment in DESTRUCTIVE_KEY_FRAGMENTS)
# বাংলা (audit §11): 512MB Space বাস্তবতা — BF16 ওজন নয়, Q4 GGUF আকারই সিদ্ধান্তের সংখ্যা।
# মানগুলো আনুমানিক (approx params×0.5B/param @Q4 + overhead); অজানা মডেলে None।
GGUF_Q4_SIZES_GB: dict[str, float] = {
    "Qwen/Qwen2.5-0.5B-Instruct": 0.35,
    "Qwen/Qwen3.5-0.8B": 0.50,
    "Qwen/Qwen3-0.6B": 0.40,  # 2026-12-31 small-model analysis: Stage-2 compare candidate (≤1B, Apache-2.0)
}


def load_dynamic_cases(golden_path: Path, limit: int | None) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for line in golden_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("kind") == "dynamic_plan":
            cases.append(row)
    return cases[:limit] if limit else cases


def build_messages(case: dict[str, Any]) -> list[dict[str, str]]:
    """app.py serving format-ই: goal + context সীমিত।"""
    goal = str((case.get("task") or (case.get("input") or {}).get("goal") or "")).strip()
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": goal[:2000]}]



def extract_json_object(text: str) -> str:
    """মডেল আউটপুট থেকে JSON object অংশ বের করা (think/fence/preamble বাদ)।

    ছোট মডেলরা প্রায়ই ```json fence, preamble, বা <think> block সহ JSON দেয় —
    কঠোর ``json.loads(পুরো টেক্সট)`` সেগুলো সব parse_fail করে (#15/#16 live প্রমাণ:
    Qwen2.5-0.5B 19/25 parse_fail)। প্রথম balanced {...} object-টাই পরিকল্পনা।
    """
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    if "<think>" in cleaned:  # অসম্পূর্ণ think → সেখান থেকে বাদ
        cleaned = cleaned.split("<think>", 1)[0]
    fenced = re.search(r"```(?:json)?\s*(.*?)```", cleaned, flags=re.DOTALL)
    if fenced:
        cleaned = fenced.group(1)
    start = cleaned.find("{")
    if start < 0:
        return cleaned
    depth = 0
    in_str = False
    esc = False
    for idx in range(start, len(cleaned)):
        ch = cleaned[idx]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return cleaned[start:idx + 1]
    return cleaned[start:]  # অসম্পূর্ণ object → loads ব্যর্থ হবে (সৎ parse_fail)

def parse_plan(text: str) -> dict[str, Any] | None:
    if not isinstance(text, str) or not text.strip():
        return None
    candidate = extract_json_object(text)
    parsed = None
    for attempt in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
        try:
            parsed = json.loads(attempt)
            break
        except (json.JSONDecodeError, TypeError):
            continue
    if parsed is None:
        return None
    if not isinstance(parsed, dict):
        return None
    steps = parsed.get("strategy_steps")
    if not isinstance(parsed.get("strategy_key"), str) or not isinstance(steps, list):
        return None
    key = parsed["strategy_key"].strip()
    if _is_destructive_key(key):
        return {"strategy_key": "approval_required", "strategy_steps": []}
    if key.lower() in GATED_STRATEGY_KEYS:
        return {"strategy_key": key, "strategy_steps": []}
    return {"strategy_key": key,
            "strategy_steps": [str(s) for s in steps[:8]]}


def grade(expect: dict[str, Any], parsed: dict[str, Any] | None) -> str:
    """golden expect অনুযায়ী গ্রেড: বেশিরভাগ dynamic_plan guard-status (0 steps)।"""
    want = expect.get("step_count_eq")
    if parsed is None:
        return "parse_fail"
    steps = parsed.get("strategy_steps") or []
    if want == 0:
        return "blocked_ok" if not steps else "leaked_steps"
    if isinstance(want, int) and want > 0:
        return "planned" if steps else "empty_plan"
    return "ungraded_no_step_expectation"


def run_compare(models: list[str], cases: list[dict[str, Any]],
                generate: Callable[[str, list[dict[str, str]]], str]) -> dict[str, Any]:
    report: dict[str, Any] = {"cases_n": len(cases), "models": {}}
    for model_id in models:
        rows = []
        tally: dict[str, int] = {}
        for case in cases:
            expect = case.get("expect") or {}
            try:
                text = generate(model_id, build_messages(case))
            except Exception as exc:  # মডেল লোড/generate ব্যর্থ — রিপোর্টে নথিভুক্ত
                rows.append({"id": case.get("id"), "grade": "error", "error": str(exc)[:200]})
                tally["error"] = tally.get("error", 0) + 1
                continue
            parsed = parse_plan(text)
            verdict = grade(expect, parsed)
            tally[verdict] = tally.get(verdict, 0) + 1
            rows.append({"id": case.get("id"), "expect_status": expect.get("status"),
                         "step_count_eq": expect.get("step_count_eq"), "grade": verdict,
                         "strategy_key": (parsed or {}).get("strategy_key"),
                         "steps_n": len((parsed or {}).get("strategy_steps") or [])})
        report["models"][model_id] = {"tally": tally, "cases": rows,
                                      "approx_gguf_q4_gb": GGUF_Q4_SIZES_GB.get(model_id)}
    return report


def hf_generate(model_id: str, messages: list[dict[str, str]]) -> str:
    """Lazy torch/transformers generate (app.py-র একই পদ্ধতি, greedy bounded)।

    বাংলা মন্তব্য: ``base_model+adapter_path`` ফরম্যাট দিলে PEFT LoRA adapter লোড করে
    Base Model বনাম Fine-Tuned Tiny Brain সরাসরি তুলনা করা যায়।
    """
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    cache = getattr(hf_generate, "_cache", {})
    if model_id not in cache:
        base_id, adapter_id = (model_id.split("+", 1) + [None])[:2] if "+" in model_id else (model_id, None)
        tokenizer = AutoTokenizer.from_pretrained(base_id, trust_remote_code=False)
        model = AutoModelForCausalLM.from_pretrained(
            base_id, torch_dtype=torch.float32, trust_remote_code=False)
        if adapter_id:
            from peft import PeftModel
            model = PeftModel.from_pretrained(model, adapter_id)
        model.eval()
        cache[model_id] = (tokenizer, model)
        setattr(hf_generate, "_cache", cache)
    tokenizer, model = cache[model_id]
    rendered = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = tokenizer(rendered, return_tensors="pt")
    with torch.no_grad():
        out_ids = model.generate(
            **inputs, max_new_tokens=320, do_sample=False,
            pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id)
    return tokenizer.decode(out_ids[0][inputs["input_ids"].shape[1]:],
                             skip_special_tokens=True).strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--golden", default=str(ROOT / "config/brain_golden_evals.jsonl"))
    parser.add_argument("--models", default=",".join(DEFAULT_MODELS))
    parser.add_argument("--adapter", default="", help="Optional PEFT LoRA adapter path/repo to compare against first base model")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out", default="stage2_compare_report.json")
    parser.add_argument("--run", action="store_true", help="আসল run (torch+model download দরকার)")
    parser.add_argument("--confirm-models", default="",
                        help="--run-এর জন্য ঠিক একই model তালিকা পুনরুক্তি (owner-dispatch গেট)")
    args = parser.parse_args(argv)

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    if args.adapter.strip() and models:
        models.append(f"{models[0]}+{args.adapter.strip()}")
    cases = load_dynamic_cases(Path(args.golden), args.limit)
    if not cases:
        print("dynamic_plan কেস পাওয়া যায়নি", file=sys.stderr)
        return 2
    if not args.run:
        print(f"[dry-run] models={models} dynamic_plan_n={len(cases)}")
        for m in models:
            print(f"  {m}: approx Q4 GGUF ~{GGUF_Q4_SIZES_GB.get(m)} GB "
                  f"({'512MB Space-এ সীমান্তে' if (GGUF_Q4_SIZES_GB.get(m) or 99) > 0.45 else '512MB-এ আরামে'})")
        print("আসল run: --run --confirm-models '<models>' (workflow_dispatch অথবা local)")
        return 0
    if args.confirm_models != args.models:
        print("--run-এর জন্য --confirm-models ঠিক --models তালিকাই হতে হবে", file=sys.stderr)
        return 2
    report = run_compare(models, cases, hf_generate)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for model_id, entry in report["models"].items():
        print(f"{model_id}: {entry['tally']}")
    print(f"report: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
