"""Auto-generated Kaggle kernel template for :mod:`core.routing.kaggle_orchestrator`."""

KERNEL_TEMPLATE = r'''#!/usr/bin/env python3
# SupremeAI Auto-Generated Kaggle Kernel (issue #439 REAL runtime)
# Job ID: __JOB_ID__
# Task Type: __TASK_TYPE__
import json
import sys
import traceback
import urllib.request
from datetime import datetime

JOB_ID = "__JOB_ID__"
CALLBACK_URL = "__CALLBACK_URL__"
CALLBACK_TOKEN = "__CALLBACK_TOKEN__"  # placeholder template
JOB_PAYLOAD = json.loads(r"""__PAYLOAD_JSON__""")


def callback(status, result=None, error=None):
    payload = {
        "job_id": JOB_ID,
        "status": status,
        "result": result or {},
        "error": error,
        "completed_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        "kaggle_metadata": {"kernel_output": "/kaggle/working/output.json"},
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        CALLBACK_URL,
        data=data,
        headers={"Content-Type": "application/json", "X-Callback-Token": CALLBACK_TOKEN},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            print("callback sent:", response.read().decode()[:200])
    except Exception as exc:
        print("callback failed:", exc)


def _download_dataset(url, dest):
    if url.startswith("kaggle://"):
        import subprocess

        subprocess.run(
            ["kaggle", "datasets", "download", "-p", dest, url.split("kaggle://", 1)[1]],
            check=True,
        )
        return dest
    urllib.request.urlretrieve(url, dest)
    return dest


def _run_lora_finetune(
    *,
    default_model: str,
    default_lr: float,
    default_r: int,
    default_alpha: int,
    dataset_file: str,
    fallback_samples: list | None,
    samples_file: str | None,
    target_modules: list | None,
    format_fn,
    batched: bool,
    max_length: int,
    output_dir: str,
    save_dir: str,
    extra_result: dict,
    loss_key: str = "train_loss",
):
    """Shared LoRA fine-tune helper used by training_run and both dual-brain recipes."""
    import subprocess

    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-q", "transformers", "peft", "datasets"],
        check=False,
    )
    from datasets import load_dataset
    from peft import LoraConfig, get_peft_model
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        DataCollatorForLanguageModeling,
        Trainer,
        TrainingArguments,
    )

    base_model = JOB_PAYLOAD.get("base_model", default_model)
    hp = JOB_PAYLOAD.get("hyperparameters", {}) or {}
    epochs = int(hp.get("epochs", 1))
    lr = float(hp.get("learning_rate", default_lr))
    batch_size = int(hp.get("batch_size", 2))
    r_dim = int(hp.get("lora_r", default_r))
    lora_alpha = int(hp.get("lora_alpha", default_alpha))

    ds_url = JOB_PAYLOAD.get("dataset_url")
    ds_name = JOB_PAYLOAD.get("dataset_name")
    if ds_url:
        _download_dataset(ds_url, dataset_file)
        ds = load_dataset("json", data_files=dataset_file, split="train")
    elif ds_name:
        ds = load_dataset(ds_name, split="train")
    elif fallback_samples is not None and samples_file is not None:
        samples = JOB_PAYLOAD.get("samples") or fallback_samples
        with open(samples_file, "w", encoding="utf-8") as f:
            for s in samples:
                f.write(json.dumps(s) + "\n")
        ds = load_dataset("json", data_files=samples_file, split="train")
    else:
        raise ValueError("payload needs dataset_url or dataset_name")

    tokenizer = AutoTokenizer.from_pretrained(base_model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    model = AutoModelForCausalLM.from_pretrained(base_model)
    lora_kwargs = {"r": r_dim, "lora_alpha": lora_alpha, "lora_dropout": 0.05, "task_type": "CAUSAL_LM"}
    if target_modules is not None:
        lora_kwargs["target_modules"] = target_modules
    model = get_peft_model(model, LoraConfig(**lora_kwargs))

    ds = ds.map(
        lambda ex: tokenizer(format_fn(ex), truncation=True, max_length=max_length),
        batched=batched,
        remove_columns=ds.column_names,
    )
    trainer = Trainer(
        model=model,
        args=TrainingArguments(
            output_dir=output_dir,
            num_train_epochs=epochs,
            learning_rate=lr,
            per_device_train_batch_size=batch_size,
            logging_steps=10,
            report_to=[],
        ),
        train_dataset=ds,
        data_collator=DataCollatorForLanguageModeling(tokenizer, mlm=False),
    )
    train_result = trainer.train()
    trainer.save_model(save_dir)
    result = {
        **extra_result,
        "base_model": base_model,
        loss_key: train_result.metrics.get("train_loss"),
        "epochs_trained": epochs,
        "train_runtime_s": train_result.metrics.get("train_runtime"),
        "checkpoint_path": save_dir,
    }
    callback("success", result=result)


def run_model_training():
    """Real LoRA fine-tune (transformers + peft + datasets)."""
    text_field = JOB_PAYLOAD.get("text_field", "text")
    _run_lora_finetune(
        default_model="hf-internal-testing/tiny-random-gpt2",
        default_lr=2e-4,
        default_r=8,
        default_alpha=16,
        dataset_file="/kaggle/working/dataset.jsonl",
        fallback_samples=None,
        samples_file=None,
        target_modules=None,
        format_fn=lambda ex: ex[text_field],
        batched=True,
        max_length=512,
        output_dir="/kaggle/working",
        save_dir="/kaggle/working/adapter",
        extra_result={"task": "model_training"},
        loss_key="loss",
    )


def run_data_processing():
    """Real ETL/profile over a dataset URL."""
    import subprocess

    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pandas"], check=False)
    import pandas as pd

    ds_url = JOB_PAYLOAD.get("dataset_url")
    if not ds_url:
        raise ValueError("payload needs dataset_url")
    local = _download_dataset(ds_url, "/kaggle/working/input_data")
    if str(local).endswith(".jsonl"):
        frame = pd.read_json(local, lines=True)
    else:
        frame = pd.read_csv(local)
    profile = {
        "rows": int(len(frame)),
        "columns": list(frame.columns)[:50],
        "dtypes": {c: str(t) for c, t in list(frame.dtypes.items())[:50]},
        "null_counts": {c: int(frame[c].isna().sum()) for c in frame.columns[:50]},
    }
    frame.head(1000).to_csv("/kaggle/working/processed.csv", index=False)
    callback("success", result={"task": "data_processing", "profile": profile})


def run_batch_inference():
    """Real batch generation with a HF model."""
    import subprocess

    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "transformers"], check=False)
    from transformers import pipeline

    prompts = JOB_PAYLOAD.get("prompts") or []
    if not prompts:
        raise ValueError("payload needs prompts[]")
    base_model = JOB_PAYLOAD.get("base_model", "gpt2")
    pipe = pipeline("text-generation", model=base_model)
    outputs = [pipe(p, max_new_tokens=128)[0]["generated_text"] for p in prompts]
    callback("success", result={"task": "batch_inference", "outputs": outputs})


def run_self_healing_code():
    """Real LoRA fine-tune/eval for Brain 1: Self-Healing Engineer (Qwen-2.5-Coder)."""
    _run_lora_finetune(
        default_model="Qwen/Qwen2.5-Coder-7B-Instruct",
        default_lr=1.5e-4,
        default_r=16,
        default_alpha=32,
        dataset_file="/kaggle/working/code_dataset.jsonl",
        fallback_samples=[{
            "instruction": "Fix module import failure and boundary sanitization violation in CI",
            "input": "Error: boundary_sanitization_guard failed with violation on src/core/main.py",
            "output": "Move file to core/main.py and update relative imports to maintain federation boundaries.",
        }],
        samples_file="/kaggle/working/code_samples.jsonl",
        target_modules=["q_proj", "v_proj", "k_proj", "o_proj"],
        format_fn=lambda ex: (
            f"<|im_start|>system\nYou are SupremeAI Coding Brain (Self-Healing Engineer).<|im_end|>\n"
            f"<|im_start|>user\n{ex.get('instruction', '')}\nContext: {ex.get('input', '')}<|im_end|>\n"
            f"<|im_start|>assistant\n{ex.get('output', '')}<|im_end|>"
        ),
        batched=False,
        max_length=1024,
        output_dir="/kaggle/working/adapter_coding_brain",
        save_dir="/kaggle/working/adapter_coding_brain",
        extra_result={
            "task": "self_healing_code",
            "brain": "Brain 1 (Self-Healing Engineer)",
            "heuristics": [
                "Boundary enforcement: always map to satellite mirror folders",
                "Non-regression: verify with local boundary and contract guards before push",
            ],
        },
    )


def run_customer_reasoning():
    """Real LoRA fine-tune/eval for Brain 2: Customer Intelligence (DeepSeek-R1-Distill-Qwen)."""
    _run_lora_finetune(
        default_model="deepseek-ai/DeepSeek-R1-Distill-Qwen-7B",
        default_lr=1.5e-4,
        default_r=16,
        default_alpha=32,
        dataset_file="/kaggle/working/reasoning_dataset.jsonl",
        fallback_samples=[{
            "query": "How do I ensure my custom agent adheres to federation policies?",
            "thought": "The user is concerned about policy compliance and automated PR landing. I should guide them empathetically with actionable 3-step advice.",
            "response": "To ensure your agent runs smoothly within the federation, follow these three steps: (1) Check issue claim; (2) Anchor domain paths to satellite mirrors; (3) Verify with local guards prior to push.",
        }],
        samples_file="/kaggle/working/reasoning_samples.jsonl",
        target_modules=["q_proj", "v_proj", "k_proj", "o_proj"],
        format_fn=lambda ex: (
            f"<｜User｜>{ex.get('query', '')}<｜Assistant｜><thought>\n"
            f"{ex.get('thought', '')}\n</thought>\n{ex.get('response', '')}"
        ),
        batched=False,
        max_length=1024,
        output_dir="/kaggle/working/adapter_customer_intelligence",
        save_dir="/kaggle/working/adapter_customer_intelligence",
        extra_result={
            "task": "customer_reasoning",
            "brain": "Brain 2 (Customer Intelligence Advisor)",
            "heuristics": [
                "Customer clarity: precede final recommendation with structured chain-of-thought",
                "High-EQ tone: validate user problem and provide concrete code or action steps",
            ],
        },
    )


TASK_HANDLERS = {
    "model_fine_tuning": run_model_training,
    "training_run": run_model_training,
    "data_processing": run_data_processing,
    "batch_inference": run_batch_inference,
    "self_healing_code": run_self_healing_code,
    "customer_reasoning": run_customer_reasoning,
}


def main():
    try:
        handler = TASK_HANDLERS.get(JOB_PAYLOAD.get("task_type") or "__TASK_TYPE__")
        if handler is None:
            callback(
                "failed",
                error=(
                    "task_type not supported on the Kaggle runtime yet - honest "
                    "failure (issue #439): supported = "
                    + ", ".join(sorted(TASK_HANDLERS))
                ),
            )
            return
        handler()
    except Exception as exc:
        callback("failed", error=traceback.format_exc())


if __name__ == "__main__":
    main()
'''
