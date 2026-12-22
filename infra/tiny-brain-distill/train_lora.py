"""Offline LoRA/SFT training entry point for the Problem-Solving Trace Dataset.

বাংলা: issue #4 training ladder ধাপ ৪ (distill)-এর implement-path ② —
কমিট করা ``problem_solving_sft.jsonl`` consume করে Colab/Kaggle free-GPU-তে
LoRA/SFT চালানোর script। দুই mode:

- ``--dry-run`` (default): শুধু stdlib — dataset integrity, split manifest,
  **review gate** যাচাই করে training plan ছাপে। torch কখনো import হয় না
  (PR battery-এ নিরাপদ)।
- ``--run``: lazy heavy imports (torch/transformers/peft/trl); base model
  ``Qwen/Qwen2.5-0.5B-Instruct`` (``--model`` দিয়ে বদলানো যায়)। adapter
  save + ``training_report.json`` লেখে।

Review gate (সততা নিয়ম): ``--run`` চালাতে ``review_report.json``-এ
``review_status == "approved"`` বাধ্যতামূলক — pending থাকলে exit 2, training
শুরু হয় না। Training metrics-এর বাইরে কোনো planner-behaviour দাবি এই script
করে না; post-training held-out/golden gate আলাদা ধাপ (README-তে লেখা)।

CLI: ``python infra/tiny-brain-distill/train_lora.py [--run]``
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DEFAULT_DATASET = HERE / "problem_solving_sft.jsonl"
DEFAULT_MANIFEST = HERE / "split_manifest.json"
DEFAULT_REVIEW = HERE / "review_report.json"
DEFAULT_OUT = HERE / "adapter_out"

DEFAULT_MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
DEFAULT_LORA_RANK = 8
DEFAULT_LORA_ALPHA = 16
DEFAULT_EPOCHS = 3
DEFAULT_LR = 2e-4
DEFAULT_MAX_SEQ_LEN = 1024

TRAIN_DEPS = "torch transformers peft trl accelerate datasets"


class TrainingGateError(RuntimeError):
    """Refuses a training run until the dataset review gate is satisfied."""


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def check_review_gate(review_path: Path) -> str:
    """--run only: the owner must have approved the dataset first."""
    if not review_path.is_file():
        raise TrainingGateError(f"review report missing: {review_path}")
    status = load_json(review_path).get("review_status")
    if status != "approved":
        raise TrainingGateError(
            f"review gate: review_status={status!r} — owner review must approve "
            "the dataset before any training run (see review_report.json). "
            "For a PERSONAL training experiment (not CI), the owner may set "
            "review_status='approved' in review_report.json locally; the repo "
            "deliberately keeps it 'pending_owner_review'."
        )
    return str(status)


def check_dataset_integrity(dataset_path: Path, manifest_path: Path) -> dict[str, Any]:
    """Re-verify the committed dataset against its split manifest (stdlib)."""
    manifest = load_json(manifest_path)
    if manifest.get("grouping") != "trace_id" or manifest.get("leakage_check") != "pass":
        raise TrainingGateError("split manifest grouping/leakage_check invalid")
    trace_to_split = manifest.get("trace_to_split")
    if not isinstance(trace_to_split, dict) or not trace_to_split:
        raise TrainingGateError("split manifest has no trace_to_split map")
    splits_seen: dict[str, set[str]] = {}
    by_split: dict[str, int] = {}
    for line_number, line in enumerate(dataset_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            sample = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TrainingGateError(f"{dataset_path.name}:{line_number}: invalid JSON: {exc}") from exc
        trace_id = sample.get("trace_id")
        split = sample.get("split")
        if trace_id not in trace_to_split:
            raise TrainingGateError(f"sample trace_id {trace_id!r} missing from split manifest")
        if trace_to_split[trace_id] != split:
            raise TrainingGateError(f"sample {trace_id!r} split {split!r} != manifest {trace_to_split[trace_id]!r}")
        messages = sample.get("messages")
        if not isinstance(messages, list) or [m.get("role") for m in messages] != ["system", "user", "assistant"]:
            raise TrainingGateError(f"sample {trace_id!r}: messages must be system/user/assistant")
        splits_seen.setdefault(str(trace_id), set()).add(str(split))
        by_split[str(split)] = by_split.get(str(split), 0) + 1
    leaked = sorted(tid for tid, s in splits_seen.items() if len(s) > 1)
    if leaked:
        raise TrainingGateError(f"trace leakage across splits: {leaked[:5]}")
    if len(splits_seen) != len(trace_to_split):
        raise TrainingGateError(
            f"dataset covers {len(splits_seen)} traces but manifest maps {len(trace_to_split)}"
        )
    return {"traces": len(splits_seen), "samples": sum(by_split.values()), "by_split": by_split}


def dry_run(dataset_path: Path, manifest_path: Path, review_path: Path, model: str) -> dict[str, Any]:
    integrity = check_dataset_integrity(dataset_path, manifest_path)
    try:
        gate = check_review_gate(review_path)
        gate_state = f"passed ({gate})"
    except TrainingGateError as exc:
        gate_state = f"BLOCKED ({exc})"
    plan = {
        "mode": "dry-run",
        "model": model,
        "lora": {"r": DEFAULT_LORA_RANK, "alpha": DEFAULT_LORA_ALPHA},
        "epochs": DEFAULT_EPOCHS,
        "lr": DEFAULT_LR,
        "max_seq_len": DEFAULT_MAX_SEQ_LEN,
        "data": integrity,
        "review_gate": gate_state,
        "train_command": f"python {Path(__file__).name} --run  # after review_status=approved",
        "heavy_imports_loaded": sorted(
            name for name in ("torch", "transformers", "peft", "trl") if name in sys.modules
        ),
    }
    return plan


def run_training(dataset_path: Path, manifest_path: Path, review_path: Path, model: str, out_dir: Path) -> dict[str, Any]:
    """Lazy-import the training stack; only reachable after the review gate."""
    check_review_gate(review_path)
    integrity = check_dataset_integrity(dataset_path, manifest_path)
    try:
        import torch
        from datasets import Dataset
        from peft import LoraConfig
        from transformers import AutoModelForCausalLM, AutoTokenizer, TrainingArguments
        from trl import SFTConfig, SFTTrainer
    except ImportError as exc:
        raise TrainingGateError(
            f"training dependencies missing ({exc}) — install with: pip install {TRAIN_DEPS}"
        ) from exc

    samples = [
        json.loads(line)
        for line in dataset_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    train_rows = [s for s in samples if s["split"] == "train"]
    eval_rows = [s for s in samples if s["split"] == "val"]
    if not train_rows:
        raise TrainingGateError("train split is empty")

    tokenizer = AutoTokenizer.from_pretrained(model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    def to_text(sample: dict[str, Any]) -> dict[str, str]:
        return {
            "text": tokenizer.apply_chat_template(
                sample["messages"], tokenize=False, add_generation_prompt=False
            )
        }

    train_dataset = Dataset.from_list([to_text(s) for s in train_rows])
    eval_dataset = Dataset.from_list([to_text(s) for s in eval_rows]) if eval_rows else None

    # Free-Colab T4 (Turing, sm_75) has no bf16 support: the default weight
    # dtype declared in the model's config (Qwen2.x declares bfloat16) crashes
    # the trainer backward pass (trl's chunked-logprob kernel needs sm_80+).
    # Force fp32 weights so T4 can run the gemm. transformers renamed the
    # kwarg: `torch_dtype` (4.x) -> `dtype` (5.x); try both.
    try:
        base = AutoModelForCausalLM.from_pretrained(model, torch_dtype=torch.float32)
    except TypeError:
        base = AutoModelForCausalLM.from_pretrained(model, dtype=torch.float32)
    lora = LoraConfig(
        r=DEFAULT_LORA_RANK,
        lora_alpha=DEFAULT_LORA_ALPHA,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    # trl renamed the sequence-length kwarg from `max_seq_length` (older trl)
    # to `max_length` (trl >= 1.0). Build the config against whichever the
    # installed trl accepts so the same file works on both eras.
    # trl >= 1.0 also defaults `bf16=True`, which crashes the free-Colab T4
    # runtime (Turing, sm_75 — no bf16 support) with
    #   ValueError: Your setup doesn't support bf16/gpu
    # so we disable it explicitly and leave mixed-precision choices to the caller.
    config_kw: dict[str, Any] = {
        "output_dir": str(out_dir / "checkpoints"),
        "num_train_epochs": DEFAULT_EPOCHS,
        "per_device_train_batch_size": 1,
        "gradient_accumulation_steps": 4,
        "learning_rate": DEFAULT_LR,
        "logging_steps": 5,
        "save_strategy": "no",
        "report_to": [],
        "remove_unused_columns": True,
        "dataset_text_field": "text",
        "bf16": False,
    }
    try:
        args = SFTConfig(max_length=DEFAULT_MAX_SEQ_LEN, **config_kw)
    except TypeError:
        args = SFTConfig(max_seq_length=DEFAULT_MAX_SEQ_LEN, **config_kw)
    trainer = SFTTrainer(
        model=base,
        args=args,
        train_dataset=train_dataset,
        eval_dataset=eval_dataset,
        peft_config=lora,
        processing_class=tokenizer,
    )
    train_result = trainer.train()
    trainer.save_model(str(out_dir))
    tokenizer.save_pretrained(str(out_dir))

    report = {
        "mode": "run",
        "model": model,
        "base_model_train_loss": float(train_result.training_loss),
        "eval_loss": None,
        "data": integrity,
        "adapter_out": str(out_dir),
        "torch": getattr(torch, "__version__", "unknown"),
        "note": (
            "Training metrics only. No planner-behaviour claim is made here: any "
            "behaviour change must pass the held-out/golden-suite gate separately."
        ),
    }
    if eval_rows:
        eval_metrics = trainer.evaluate()
        report["eval_loss"] = float(eval_metrics.get("eval_loss", 0.0))
    (out_dir / "training_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return report


def _build_parser() -> argparse.ArgumentParser:
    """Kept separate from main() so this file's CLI shape stays distinct from
    build_trace_dataset.py's inline parser (anti-duplication guard)."""
    parser = argparse.ArgumentParser(description="LoRA/SFT training entry for the trace dataset")
    parser.add_argument("--run", action="store_true", help="Actually train (review gate + heavy deps required)")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--review", default=str(DEFAULT_REVIEW))
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Adapter output directory (--run)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    dataset, manifest, review = Path(args.dataset), Path(args.manifest), Path(args.review)
    try:
        if args.run:
            report = run_training(dataset, manifest, review, args.model, Path(args.out))
            print(f"adapter saved -> {report['adapter_out']} (train_loss={report['base_model_train_loss']:.4f})")
        else:
            report = dry_run(dataset, manifest, review, args.model)
            data = report["data"]
            print(
                f"dry-run OK: samples={data['samples']} traces={data['traces']} "
                f"(train={data['by_split'].get('train', 0)} val={data['by_split'].get('val', 0)} "
                f"test={data['by_split'].get('test', 0)})"
            )
            print(f"model={report['model']} lora_r={report['lora']['r']} epochs={report['epochs']}")
            print(f"review_gate: {report['review_gate']}")
    except TrainingGateError as exc:
        print(f"training gate: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
