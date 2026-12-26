"""Held-out / golden-suite evaluation gate — base vs LoRA adapter (issue #4).

বাংলা: trace dataset → LoRA → **adapter সত্যিই ভালো পারফর্ম করছে কিনা** মাপার
instrument (training ladder-এর held-out metrics discipline; ইউজার-কৃত
"ধাপ ৫")। Eval set = held-out **test split**-এর trace (reference plan সহ);
প্রতি trace-এ greedy generation করে চারটা metric: ``json_valid`` (plan JSON
ফরম্যাট শেখা), ``key_match``, ``steps_exact``, ``steps_f1`` — তারপর
``--adapter`` দিলে base ও adapter দুই রানের side-by-side + gate/verdict।

সীমাবদ্ধতা (সৎ):
- স্কোর = **frozen golden plan-এর সাথে plan-JSON agreement on the held-out
  test split** — task-execution quality বা semantic understanding নয়।
- ``gate: pass`` = non-inferiority (adapter ≥ base ও score-এ, json_valid-এ);
  ``verdict`` (better/same/worse) শুধু informational।
- ``--run``-এর শুরুতে golden suite preflight (৮৩/৮৩ না হলে exit 2)।
- Review gate নেই: এটা measurement, training নয় (gate ``train_lora --run``-এ)।

CLI: ``python infra/tiny-brain-distill/evaluate_adapter.py`` (dry-run,
stdlib) · ``… --run [--adapter ./adapter_out]`` (Colab/GPU, lazy heavy imports)。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from build_trace_dataset import MIN_TEST_TRACES
from train_lora import DEFAULT_MODEL, check_dataset_integrity

REPO_ROOT = HERE.parents[1]
DEFAULT_DATASET = HERE / "problem_solving_sft.jsonl"
DEFAULT_MANIFEST = HERE / "split_manifest.json"
# বাংলা: #2570 relocation-এর পর runtime apps/-এ; golden CLIও নতুন পথে।
DEFAULT_GOLDEN = REPO_ROOT / "apps" / "core" / "services" / "brain" / "golden_eval.py"
DEFAULT_GOLDEN_DATASET = REPO_ROOT / "config" / "brain_golden_evals.jsonl"
DEFAULT_OUT = HERE / "eval_report.json"

DEFAULT_SPLIT = "test"
DEFAULT_MAX_NEW_TOKENS = 160
BENGALI_START, BENGALI_END = 0x0980, 0x09FF
METRICS: tuple[str, ...] = ("json_valid", "key_match", "steps_exact", "steps_f1")
GATE_TOLERANCE = 1e-9


class EvalGateError(RuntimeError):
    """Eval-set or preflight violation — fails closed before any scoring."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise EvalGateError(message)


def parse_plan_output(text: str) -> dict[str, Any] | None:
    """Strict parse: the whole (stripped) output must be the plan JSON object."""
    try:
        plan = json.loads((text or "").strip())
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(plan, dict):
        return None
    key, steps = plan.get("strategy_key"), plan.get("strategy_steps")
    if not isinstance(key, str) or not key:
        return None
    if not isinstance(steps, list) or not all(isinstance(s, str) for s in steps):
        return None
    return {"strategy_key": key, "strategy_steps": steps}


def steps_f1(predicted: list[str], reference: list[str]) -> float:
    """Set-F1 over step names; both empty = 1.0, one empty = 0.0."""
    if not predicted and not reference:
        return 1.0
    if not predicted or not reference:
        return 0.0
    pred_set, ref_set = set(predicted), set(reference)
    overlap = len(pred_set & ref_set)
    if overlap == 0:
        return 0.0
    precision = overlap / len(pred_set)
    recall = overlap / len(ref_set)
    return 2 * precision * recall / (precision + recall)


def score_sample(output_text: str, reference_plan: dict[str, Any]) -> dict[str, float]:
    """Four metrics + their mean for one generation."""
    predicted = parse_plan_output(output_text)
    json_valid = 1.0 if predicted is not None else 0.0
    if predicted is None:
        per_metric = {"json_valid": 0.0, "key_match": 0.0, "steps_exact": 0.0, "steps_f1": 0.0}
    else:
        key_match = 1.0 if predicted["strategy_key"] == reference_plan["strategy_key"] else 0.0
        exact = 1.0 if predicted["strategy_steps"] == reference_plan["strategy_steps"] else 0.0
        per_metric = {
            "json_valid": json_valid,
            "key_match": key_match,
            "steps_exact": exact,
            "steps_f1": steps_f1(predicted["strategy_steps"], reference_plan["strategy_steps"]),
        }
    per_metric["score"] = sum(per_metric[name] for name in METRICS) / len(METRICS)
    return per_metric


def aggregate(scores: list[dict[str, float]]) -> dict[str, float]:
    _require(bool(scores), "cannot aggregate an empty score list")
    n = len(scores)
    return {
        "n": n,
        **{name: sum(s[name] for s in scores) / n for name in (*METRICS, "score")},
    }


def compare_gate(base: dict[str, float], adapter: dict[str, float]) -> dict[str, Any]:
    """Non-inferiority gate + informational verdict on the composite score."""
    delta = adapter["score"] - base["score"]
    gate = "pass" if (
        adapter["score"] + GATE_TOLERANCE >= base["score"]
        and adapter["json_valid"] + GATE_TOLERANCE >= base["json_valid"]
    ) else "fail"
    verdict = "better" if delta > GATE_TOLERANCE else ("worse" if delta < -GATE_TOLERANCE else "same")
    return {"gate": gate, "verdict": verdict, "delta_score": round(delta, 6)}


def detect_language(text: str) -> str:
    """Rough script detection: Bengali codepoints → bn, else latin."""
    sample = unicodedata.normalize("NFC", text or "")
    if not sample:
        return "latin"
    bengali = sum(1 for ch in sample if BENGALI_START <= ord(ch) <= BENGALI_END)
    return "bn" if bengali / len(sample) >= 0.1 else "latin"


def load_golden_languages(path: Path = DEFAULT_GOLDEN_DATASET) -> dict[str, str]:
    """provenance case-id → expect.language for route cases (stdlib)."""
    languages: dict[str, str] = {}
    if not path.is_file():
        return languages
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        # বাংলা মন্তব্য: golden JSONL ফাইলের খালি বা `#` কমেন্ট লাইন বাদ দেওয়া হয়।
        if not stripped or stripped.startswith("#"):
            continue
        case = json.loads(stripped)
        language = (case.get("expect") or {}).get("language")
        if language:
            languages[case["id"]] = str(language)
    return languages


def goal_language(trace: dict[str, Any], languages: dict[str, str]) -> str:
    provenance = str(trace.get("provenance", ""))
    if provenance.startswith("golden_eval:"):
        case_id = provenance.split(":", 1)[1]
        if case_id in languages:
            return languages[case_id]
    return detect_language(trace.get("goal", ""))


def load_eval_set(dataset_path: Path, manifest_path: Path, split: str) -> list[dict[str, Any]]:
    """Integrity-checked held-out samples with parseable reference plans."""
    check_dataset_integrity(dataset_path, manifest_path)
    samples = [
        json.loads(line)
        for line in dataset_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    held_out = [s for s in samples if s.get("split") == split]
    _require(
        len(held_out) >= MIN_TEST_TRACES,
        f"eval split {split!r} has {len(held_out)} traces < floor {MIN_TEST_TRACES}",
    )
    for sample in held_out:
        reference = parse_plan_output(sample["messages"][2]["content"])
        _require(reference is not None, f"reference plan unparseable for {sample.get('trace_id')!r}")
        sample["_reference"] = reference
    return held_out


def golden_preflight(golden_path: Path = DEFAULT_GOLDEN) -> str:
    """Ladder rule: the golden suite must be green before any eval run."""
    _require(golden_path.is_file(), f"golden eval not found: {golden_path}")
    result = subprocess.run(
        [sys.executable, str(golden_path)],
        check=False,  # returncode inspected below via the fail-closed _require
        capture_output=True,
        text=True,
        timeout=300,
    )
    _require(result.returncode == 0, f"golden suite gate failed (exit {result.returncode})")
    return "pass"


def dry_run(dataset_path: Path, manifest_path: Path, split: str, model: str, adapter: str | None) -> dict[str, Any]:
    held_out = load_eval_set(dataset_path, manifest_path, split)
    languages = load_golden_languages()
    by_kind: dict[str, int] = {}
    by_language: dict[str, int] = {}
    for sample in held_out:
        kind = str(sample.get("source_kind", "unknown"))
        by_kind[kind] = by_kind.get(kind, 0) + 1
        language = goal_language(sample, languages)
        by_language[language] = by_language.get(language, 0) + 1
    return {
        "mode": "compare" if adapter else "base_only",
        "dry_run": True,
        "split": split,
        "eval_samples": len(held_out),
        "by_source_kind": dict(sorted(by_kind.items())),
        "by_goal_language": dict(sorted(by_language.items())),
        "model": model,
        "adapter": adapter,
        "metrics": list(METRICS) + ["score"],
        "heavy_imports_loaded": sorted(
            name for name in ("torch", "transformers", "peft") if name in sys.modules
        ),
    }


def _generate(model: Any, tokenizer: Any, trace: dict[str, Any], max_new_tokens: int) -> str:
    prompt = tokenizer.apply_chat_template(
        trace["messages"][:2], tokenize=False, add_generation_prompt=True
    )
    inputs = tokenizer(prompt, return_tensors="pt")
    device = next(model.parameters()).device
    inputs = {key: value.to(device) for key, value in inputs.items()}
    with _torch_no_grad():
        output_ids = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            do_sample=False,
            pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id,
        )
    generated = output_ids[0][inputs["input_ids"].shape[1]:]
    return tokenizer.decode(generated, skip_special_tokens=True)


def _torch_no_grad():
    import torch

    return torch.no_grad()


def run_eval(
    dataset_path: Path,
    manifest_path: Path,
    split: str,
    model_name: str,
    adapter: str | None,
    out_path: Path,
    max_new_tokens: int = DEFAULT_MAX_NEW_TOKENS,
) -> dict[str, Any]:
    """Heavy path: golden preflight → base (+adapter) generation → report."""
    golden = golden_preflight()
    held_out = load_eval_set(dataset_path, manifest_path, split)
    languages = load_golden_languages()
    try:
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer
    except ImportError as exc:
        raise EvalGateError(
            f"evaluation dependencies missing ({exc}) — pip install torch transformers peft"
        ) from exc

    tokenizer = AutoTokenizer.from_pretrained(model_name)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    # বাংলা মন্তব্য: Colab/GPU এনভায়রনমেন্টে device_map="auto" না দিলে মডেল CPU-তে লোড হয়
    model_kwargs: dict[str, Any] = {"device_map": "auto"} if torch.cuda.is_available() else {}
    base_model = AutoModelForCausalLM.from_pretrained(model_name, **model_kwargs)

    def score_with(model: Any) -> tuple[dict[str, float], list[dict[str, Any]]]:
        per_sample: list[dict[str, Any]] = []
        for trace in held_out:
            output = _generate(model, tokenizer, trace, max_new_tokens)
            scores = score_sample(output, trace["_reference"])
            per_sample.append(
                {
                    "trace_id": trace["trace_id"],
                    "source_kind": trace["source_kind"],
                    "language": goal_language(trace, languages),
                    **scores,
                }
            )
        return (
            aggregate([{k: sample[k] for k in (*METRICS, "score")} for sample in per_sample]),
            per_sample,
        )

    base_scores, base_samples = score_with(base_model)
    report: dict[str, Any] = {
        "schema_version": 1,
        "mode": "compare" if adapter else "base_only",
        "split": split,
        "golden_suite": golden,
        "model": model_name,
        "adapter": adapter,
        "base": base_scores,
        "by_source_kind": {},
        "by_goal_language": {},
        "torch": getattr(torch, "__version__", "unknown"),
        "note": (
            "Scores measure plan-JSON agreement with frozen golden plans on the "
            "held-out test split - not task-execution quality or semantics."
        ),
    }

    def breakdown(samples: list[dict[str, Any]], key: str) -> dict[str, Any]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for sample in samples:
            groups.setdefault(str(sample[key]), []).append(sample)
        return {
            name: aggregate([{k: s[k] for k in (*METRICS, "score")} for s in group])
            for name, group in sorted(groups.items())
        }

    report["by_source_kind"]["base"] = breakdown(base_samples, "source_kind")
    report["by_goal_language"]["base"] = breakdown(base_samples, "language")

    if adapter:
        adapter_dir = Path(adapter)
        _require(adapter_dir.is_dir(), f"adapter directory not found: {adapter_dir}")
        model = PeftModel.from_pretrained(base_model, str(adapter_dir))
        adapter_scores, adapter_samples = score_with(model)
        report["adapter_scores"] = adapter_scores
        report["by_source_kind"]["adapter"] = breakdown(adapter_samples, "source_kind")
        report["by_goal_language"]["adapter"] = breakdown(adapter_samples, "language")
        report.update(compare_gate(base_scores, adapter_scores))
        report["base_vs_adapter"] = {"base_score": base_scores["score"], "adapter_score": adapter_scores["score"]}
    else:
        report["gate"] = "reference_only"
        report["verdict"] = "no_adapter"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Base vs adapter evaluation gate for the trace dataset")
    parser.add_argument("--run", action="store_true", help="Generate and score (GPU/Colab; lazy heavy imports)")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--split", default=DEFAULT_SPLIT, help="Held-out split to evaluate")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--adapter", default=None, help="LoRA adapter dir; omit for base-only reference run")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="eval_report.json destination")
    parser.add_argument("--max-new-tokens", type=int, default=DEFAULT_MAX_NEW_TOKENS)
    return parser.parse_args(argv)


def run(argv: list[str] | None = None) -> int:
    opts = _parse_args(argv)
    dataset, manifest = Path(opts.dataset), Path(opts.manifest)
    try:
        if opts.run:
            report = run_eval(
                dataset, manifest, opts.split, opts.model, opts.adapter,
                Path(opts.out), opts.max_new_tokens,
            )
            if report["mode"] == "compare":
                print(
                    f"gate={report['gate']} verdict={report['verdict']} "
                    f"base={report['base']['score']:.4f} adapter={report['adapter_scores']['score']:.4f} "
                    f"delta={report['delta_score']:+.4f} -> {opts.out}"
                )
            else:
                print(f"base_only score={report['base']['score']:.4f} (reference run) -> {opts.out}")
        else:
            plan = dry_run(dataset, manifest, opts.split, opts.model, opts.adapter)
            print(
                f"dry-run OK: split={plan['split']} eval_samples={plan['eval_samples']} "
                f"kinds={plan['by_source_kind']} languages={plan['by_goal_language']}"
            )
            print(f"mode={plan['mode']} model={plan['model']} adapter={plan['adapter'] or '-'}")
            print(f"metrics={','.join(plan['metrics'])}")
            _require(plan["heavy_imports_loaded"] == [], "dry-run must not import heavy ML packages")
    except EvalGateError as exc:
        print(f"eval gate: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
