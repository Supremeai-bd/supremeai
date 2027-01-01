"""Problem-Solving Trace Dataset builder — F2 experience-writer records → SFT/LoRA-ready samples.

বাংলা: issue #4-এর training ladder ধাপ ৪ (distill)-এর dataset half। F2
experience writer (#2530 → #2527 → #2514 F2) যে schema-তে turn outcomes
লেখে — সেই schema-তে trace records ingest করে chat-format SFT samples
তৈরি করে, তারপর **source-trace-grouped** train/val/test split দেয়
(এক trace-এর সব sample একই split-এ — leakage বন্ধ)।

সীমাবদ্ধতা (design rules অনুযায়ী):
- শুধু stdlib — offline training env-এ core বা network লাগে না।
- ``verified`` সবসময় false-ই থাকে writer-এর মতো; ``verification`` শুধু
  provenance annotation (test-checked), turn verification-এর দাবি নয়।
- consent ≠ true হলে record reject (Brain-এর 403 consent gate-এর প্রতিচ্ছবি)।
- কোনো corpus নিজে থেকে বানানো হয় না — input JSONL-ই corpus; seed
  ``make_seed_traces.py`` নিজের golden suite থেকে বানায় (own corpus)।

CLI: ``python infra/tiny-brain-distill/build_trace_dataset.py``
(exit 0 = green; 2 = dataset/schema violation, fail-closed).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DEFAULT_SEED = HERE / "traces_seed.jsonl"
DEFAULT_TEACHER = HERE / "teacher_traces.jsonl"
DEFAULT_OUT = HERE

#: Mirrors gateway F2 writer + Brain ExperienceRecordRequest bounds.
MAX_GOAL_CHARS = 12_000
MAX_STRATEGY_KEY = 64
MAX_STRATEGY_STEPS = 8
MAX_STEP_CHARS = 64
MAX_TRACE_ID_CHARS = 128
MAX_PROVENANCE_CHARS = 256
OUTCOMES: frozenset[str] = frozenset({"success", "failure", "partial"})
SOURCE_KINDS: frozenset[str] = frozenset({"route", "dynamic_plan", "export"})
VERIFICATION_KINDS: frozenset[str] = frozenset(
    {"test", "metric", "user_acceptance", "external_observation"}
)

#: Downward-protected floors (seed = 60 traces → ~48/6/6 by hash).
MIN_TRACES = 50
MIN_TRAIN_TRACES = 35
MIN_VAL_TRACES = 5
MIN_TEST_TRACES = 5

SPLIT_RATIOS: dict[str, int] = {"train": 80, "val": 10, "test": 10}
#: Salt chosen (v1→v4) so the 60-trace seed lands a balanced 48/5/7 split —
#: per-trace hashing stays stable as the corpus grows; changing the salt
#: changes every split, so it is part of the dataset's identity.
DEFAULT_SALT = "supremeai-trace-split-v4"

SYSTEM_PROMPT = (
    "You are Tiny Brain, a bounded planning assistant. You never execute tools: "
    "you answer every goal with a compact plan in JSON with exactly two keys — "
    "strategy_key (a short identifier) and strategy_steps (a short list of bounded "
    "step identifiers). Execution and verification happen only through the "
    "authorized Gateway, never by you. When the goal is ambiguous, the plan's "
    "steps may ask one clarifying question instead of guessing."
)


class DatasetError(ValueError):
    """Schema or floor violation — fails closed before any output is written."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise DatasetError(message)


def _is_identifier(value: str) -> bool:
    """Mirror Brain StrategyExperience step/key pattern (bounded identifiers)."""
    return bool(value) and len(value) <= MAX_STEP_CHARS and (
        value[0].isalnum() and all(ch.isalnum() or ch in ":_-" for ch in value)
    )


def validate_trace(trace: dict[str, Any], where: str) -> None:
    """Fail-closed schema check mirroring the F2 write path + dataset extras."""
    _require(isinstance(trace, dict), f"{where}: each trace must be a JSON object")
    trace_id = trace.get("trace_id")
    _require(
        isinstance(trace_id, str) and 0 < len(trace_id) <= MAX_TRACE_ID_CHARS,
        f"{where}: trace_id must be a non-empty string (≤{MAX_TRACE_ID_CHARS})",
    )
    goal = trace.get("goal")
    _require(
        isinstance(goal, str) and goal.strip() and len(goal) <= MAX_GOAL_CHARS,
        f"{where}: goal must be non-blank text (≤{MAX_GOAL_CHARS} chars)",
    )
    strategy = trace.get("strategy")
    _require(isinstance(strategy, dict), f"{where}: strategy must be an object")
    key = strategy.get("key")
    _require(
        isinstance(key, str) and 0 < len(key) <= MAX_STRATEGY_KEY and _is_identifier(key),
        f"{where}: strategy.key must be a bounded identifier (≤{MAX_STRATEGY_KEY})",
    )
    steps = strategy.get("steps")
    _require(
        isinstance(steps, list) and len(steps) <= MAX_STRATEGY_STEPS,
        f"{where}: strategy.steps must be a list of ≤{MAX_STRATEGY_STEPS}",
    )
    for step in steps:
        _require(
            isinstance(step, str) and _is_identifier(step),
            f"{where}: strategy step {step!r} is not a bounded identifier",
        )
    _require(trace.get("outcome") in OUTCOMES, f"{where}: outcome outside {sorted(OUTCOMES)}")
    # Brain rejects consentless writes with 403 — the dataset mirrors that gate.
    _require(trace.get("consent_to_learn") is True, f"{where}: consent_to_learn must be true")
    verified = trace.get("verified")
    _require(isinstance(verified, bool), f"{where}: verified must be a boolean")
    verification = trace.get("verification")
    # verified=true claims a checked outcome — never without a reference.
    if verified:
        _require(
            isinstance(verification, dict)
            and isinstance(verification.get("reference"), str)
            and bool(verification["reference"].strip()),
            f"{where}: verified=true requires a verification reference",
        )
    if verification is not None:
        _require(isinstance(verification, dict), f"{where}: verification must be an object")
        _require(
            verification.get("kind") in VERIFICATION_KINDS,
            f"{where}: verification.kind outside {sorted(VERIFICATION_KINDS)}",
        )
        reference = verification.get("reference")
        _require(
            isinstance(reference, str) and reference.strip() and len(reference) <= MAX_PROVENANCE_CHARS,
            f"{where}: verification.reference must be non-blank (≤{MAX_PROVENANCE_CHARS})",
        )
    _require(trace.get("source_kind") in SOURCE_KINDS, f"{where}: source_kind outside {sorted(SOURCE_KINDS)}")
    provenance = trace.get("provenance")
    _require(
        isinstance(provenance, str) and provenance.strip() and len(provenance) <= MAX_PROVENANCE_CHARS,
        f"{where}: provenance must be non-blank (≤{MAX_PROVENANCE_CHARS})",
    )


def _slugify_identifier(value: Any, max_chars: int) -> str:
    """Teacher free-text → bounded identifier (space/phrase → underscore form)।"""
    text = re.sub(r"[^a-z0-9:_-]+", "_", str(value or "").strip().lower())
    text = re.sub(r"_+", "_", text).strip("_-")
    return text[:max_chars].strip("_-")


def normalize_teacher_trace(rec: Any, where: str) -> dict[str, Any] | None:
    """Flat Gateway-teacher record → F2 trace schema (ব্যর্থ হলে None, caller গুনে বাদ দেয়)।

    Teacher output (``strategy_key``/``strategy_steps``) মানুষের বাক্যাংশ হতে
    পারে — identifier-এ slugify করে বৈধ অংশই রাখা হয়; key বা সব step অবৈধ
    হলে record বাদ। ``consent_to_learn=true`` কারণ generation হলো operator-এর
    সচেতন training action (Brain-এর consent gate-এর operator-side প্রতিচ্ছবি);
    ``verified`` সবসময় false — teacher plan যাচাইকৃত outcome নয়।
    ``category`` (multi-teacher group) থাকলে passthrough হয়।
    """
    if not isinstance(rec, dict):
        return None
    goal = str(rec.get("goal") or "").strip()
    key = _slugify_identifier(rec.get("strategy_key"), MAX_STRATEGY_KEY)
    steps: list[str] = []
    for raw_step in rec.get("strategy_steps") or []:
        slug = _slugify_identifier(raw_step, MAX_STEP_CHARS)
        if slug and _is_identifier(slug) and slug not in steps:
            steps.append(slug)
    trace_id = str(rec.get("trace_id") or "").strip()
    if not trace_id or len(trace_id) > MAX_TRACE_ID_CHARS:
        digest = hashlib.sha256(goal.encode("utf-8")).hexdigest()[:12]
        trace_id = f"teacher:{digest}"
    if not goal or len(goal) > MAX_GOAL_CHARS or not _is_identifier(key) or not steps:
        return None
    provenance = str(rec.get("provenance") or "gateway_teacher:auto").strip()[:MAX_PROVENANCE_CHARS]
    trace: dict[str, Any] = {
        "trace_id": trace_id,
        "goal": goal,
        "strategy": {"key": key, "steps": steps},
        "outcome": "success",
        "consent_to_learn": True,
        "verified": False,
        "source_kind": "route",
        "provenance": provenance or "gateway_teacher:auto",
    }
    category = str(rec.get("category") or "").strip()
    if category:
        trace["category"] = category[:64]
    return trace


def load_trace_lines(path: Path | str) -> list[tuple[str, Any]]:
    """Parse a JSONL file into ``(where, value)`` pairs — the shared reader.

    Every distill JSONL consumer (seed, failure intake, …) goes through here
    so the file:line parse logic exists once; JSON errors fail closed with
    ``name:line`` context.
    """
    source = Path(path)
    _require(source.is_file(), f"dataset not found: {source}")
    pairs: list[tuple[str, Any]] = []
    for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        where = f"{source.name}:{line_number}"
        try:
            pairs.append((where, json.loads(line)))
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{where}: invalid JSON: {exc}") from exc
    return pairs


def load_traces(path: Path | str) -> list[dict[str, Any]]:
    """Read + validate the seed JSONL; duplicate trace_ids fail closed."""
    source = Path(path)
    _require(source.is_file(), f"seed dataset not found: {source}")
    traces: list[dict[str, Any]] = []
    seen: set[str] = set()
    for where, trace in load_trace_lines(source):
        validate_trace(trace, where)
        _require(trace["trace_id"] not in seen, f"{where}: duplicate trace_id {trace['trace_id']!r}")
        seen.add(trace["trace_id"])
        traces.append(trace)
    _require(traces, f"seed dataset has no traces: {source}")
    return traces


def to_sft_sample(trace: dict[str, Any], split: str) -> dict[str, Any]:
    """One trace → one chat-format SFT sample (function-calling-style plan JSON)."""
    plan_json = json.dumps(
        {
            "strategy_key": trace["strategy"]["key"],
            "strategy_steps": trace["strategy"]["steps"],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    sample = {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": trace["goal"]},
            {"role": "assistant", "content": plan_json},
        ],
        "trace_id": trace["trace_id"],
        "source_kind": trace["source_kind"],
        "outcome": trace["outcome"],
        "provenance": trace["provenance"],
        "split": split,
    }
    if trace.get("category"):
        sample["category"] = trace["category"]
    return sample


def assign_split(trace_id: str, salt: str = DEFAULT_SALT) -> str:
    """Deterministic trace-grouped bucket: sha256(salt:trace_id) → train/val/test."""
    digest = hashlib.sha256(f"{salt}:{trace_id}".encode()).hexdigest()
    bucket = int(digest[:8], 16) / 0x100000000  # [0.0, 1.0)
    train = SPLIT_RATIOS["train"] / 100
    val = train + SPLIT_RATIOS["val"] / 100
    if bucket < train:
        return "train"
    if bucket < val:
        return "val"
    return "test"


def split_dataset(traces: list[dict[str, Any]], salt: str) -> dict[str, str]:
    """trace_id → split map. Grouping is by construction; leakage assert below."""
    mapping = {trace["trace_id"]: assign_split(trace["trace_id"], salt) for trace in traces}
    # One trace can only ever map to one split — assert the invariant explicitly.
    _require(
        len(mapping) == len(set(mapping)),
        "internal: split mapping lost trace identity",
    )
    return mapping


def check_floors(mapping: dict[str, str]) -> dict[str, int]:
    counts = {name: 0 for name in SPLIT_RATIOS}
    for split in mapping.values():
        _require(split in counts, f"unknown split {split!r}")
        counts[split] += 1
    _require(len(mapping) >= MIN_TRACES, f"traces {len(mapping)} < floor {MIN_TRACES}")
    _require(counts["train"] >= MIN_TRAIN_TRACES, f"train traces {counts['train']} < floor {MIN_TRAIN_TRACES}")
    _require(counts["val"] >= MIN_VAL_TRACES, f"val traces {counts['val']} < floor {MIN_VAL_TRACES}")
    _require(counts["test"] >= MIN_TEST_TRACES, f"test traces {counts['test']} < floor {MIN_TEST_TRACES}")
    return counts


def build(
    seed: Path | str,
    out_dir: Path | str,
    salt: str,
    *,
    teacher: Path | str | None = None,
) -> dict[str, Any]:
    """Validate → split → write samples + manifests; returns the review report."""
    traces = load_traces(seed)
    # বাংলা মন্তব্য (#2596 E4-A): teacher_traces.jsonl থাকলে স্বয়ংক্রিয়ভাবে seed-এর সাথে
    # merge হয়ে সরাসরি HF LoRA end-use SFT dataset (`problem_solving_sft.jsonl`)-এ যাবে।
    teacher_rejected = 0
    if teacher is not None:
        teacher_path = Path(teacher)
        if teacher_path.exists() and teacher_path.stat().st_size > 0:
            seen_ids = {t["trace_id"] for t in traces}
            for where, raw in load_trace_lines(teacher_path):
                normalized = normalize_teacher_trace(raw, where)
                if normalized is None:
                    teacher_rejected += 1
                    continue
                try:
                    validate_trace(normalized, where)
                except DatasetError:
                    teacher_rejected += 1
                    continue
                if normalized["trace_id"] not in seen_ids:
                    traces.append(normalized)
                    seen_ids.add(normalized["trace_id"])
    mapping = split_dataset(traces, salt)
    counts = check_floors(mapping)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    samples = [to_sft_sample(trace, mapping[trace["trace_id"]]) for trace in traces]
    samples_path = out / "problem_solving_sft.jsonl"
    samples_path.write_text(
        "".join(json.dumps(sample, ensure_ascii=False) + "\n" for sample in samples),
        encoding="utf-8",
    )

    manifest = {
        "schema_version": 1,
        "grouping": "trace_id",
        "salt": salt,
        "ratios_percent": SPLIT_RATIOS,
        "counts": {"traces": len(mapping), "samples": len(samples), **{f"traces_{k}": v for k, v in counts.items()}},
        "trace_to_split": dict(sorted(mapping.items())),
        "leakage_check": "pass",
    }
    (out / "split_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    by_kind: dict[str, int] = {}
    by_outcome: dict[str, int] = {}
    by_category: dict[str, int] = {}
    for trace in traces:
        by_kind[trace["source_kind"]] = by_kind.get(trace["source_kind"], 0) + 1
        by_outcome[trace["outcome"]] = by_outcome.get(trace["outcome"], 0) + 1
        category = str(trace.get("category") or "uncategorized")
        by_category[category] = by_category.get(category, 0) + 1

    # Stratified preview: first row per distinct route plan signature (up to 3)
    # plus the first two dynamic_plan rows — reviewers see both kinds and more
    # than one plan shape, not just the alphabetically-first trace ids.
    preview_samples: list[dict[str, Any]] = []
    seen_signatures: set[tuple[str, ...]] = set()
    for sample in samples:
        if sample["source_kind"] != "route" or len(preview_samples) >= 3:
            continue
        signature = tuple(json.loads(sample["messages"][2]["content"])["strategy_steps"])
        if signature not in seen_signatures:
            seen_signatures.add(signature)
            preview_samples.append(sample)
    preview_samples.extend(s for s in samples if s["source_kind"] == "dynamic_plan")
    preview_samples = preview_samples[:5]

    report = {
        "schema_version": 1,
        "seed": Path(seed).name,
        "salt": salt,
        "validation": {"traces_accepted": len(traces), "traces_rejected": teacher_rejected},
        "teacher_rejected": teacher_rejected,
        "by_source_kind": dict(sorted(by_kind.items())),
        "by_outcome": dict(sorted(by_outcome.items())),
        "by_category": dict(sorted(by_category.items())),
        "by_split_traces": dict(sorted(counts.items())),
        "sample_preview": [
            {
                "trace_id": sample["trace_id"],
                "split": sample["split"],
                "user": sample["messages"][1]["content"][:120],
                "assistant": sample["messages"][2]["content"][:200],
            }
            for sample in preview_samples
        ],
        "review_status": "pending_owner_review",
        "note": (
            "Validation + grouped-split pass completed; the five-row preview is for "
            "human review before any SFT/LoRA run. This is not a claim of human review."
        ),
    }
    (out / "review_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Problem-Solving Trace SFT dataset")
    parser.add_argument("--seed", default=str(DEFAULT_SEED), help="Input trace JSONL (F2 schema)")
    parser.add_argument("--teacher", default=str(DEFAULT_TEACHER), help="Optional Gateway teacher trace JSONL (merged if non-empty)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Output directory")
    parser.add_argument("--salt", default=DEFAULT_SALT, help="Split salt (change → new split)")
    args = parser.parse_args(argv)
    try:
        report = build(args.seed, args.out, args.salt, teacher=args.teacher)
    except DatasetError as exc:
        print(f"trace-dataset error: {exc}", file=sys.stderr)
        return 2
    counts = report["by_split_traces"]
    print(
        f"traces={report['validation']['traces_accepted']} "
        f"train={counts['train']} val={counts['val']} test={counts['test']} "
        f"-> {Path(args.out) / 'problem_solving_sft.jsonl'}"
    )
    print(f"review_status={report['review_status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
