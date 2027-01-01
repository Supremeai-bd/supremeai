"""Tests for the Problem-Solving Trace Dataset builder (issue #4, ladder step 4)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

DISTILL_DIR = Path(__file__).resolve().parents[1]
if str(DISTILL_DIR) not in sys.path:
    sys.path.insert(0, str(DISTILL_DIR))

import build_trace_dataset as btd

SEED = DISTILL_DIR / "traces_seed.jsonl"


def _trace(**overrides):
    trace = {
        "trace_id": "golden:sample-01",
        "goal": "নতুন api key তৈরি করো",
        "strategy": {"key": "golden:route", "steps": ["use_human_review"]},
        "outcome": "success",
        "consent_to_learn": True,
        "verified": False,
        "source_kind": "route",
        "provenance": "golden_eval:sample-01",
    }
    trace.update(overrides)
    return trace


def test_valid_trace_passes_validation() -> None:
    btd.validate_trace(_trace(), "test")


@pytest.mark.parametrize(
    "overrides, fragment",
    [
        ({"consent_to_learn": False}, "consent_to_learn"),
        ({"outcome": "maybe"}, "outcome"),
        ({"provenance": ""}, "provenance"),
        ({"goal": "   "}, "goal"),
        ({"source_kind": "manual"}, "source_kind"),
        ({"strategy": {"key": "golden:route", "steps": ["has spaces"]}}, "bounded identifier"),
        ({"strategy": {"key": "", "steps": []}}, "strategy.key"),
        ({"trace_id": ""}, "trace_id"),
    ],
)
def test_invalid_traces_fail_closed(overrides, fragment) -> None:
    with pytest.raises(btd.DatasetError, match=fragment):
        btd.validate_trace(_trace(**overrides), "test")


def test_verified_true_requires_verification_reference() -> None:
    with pytest.raises(btd.DatasetError, match="verification"):
        btd.validate_trace(_trace(verified=True), "test")
    ok = _trace(
        verified=True,
        verification={"kind": "test", "reference": "golden_eval:sample-01"},
    )
    btd.validate_trace(ok, "test")


def test_split_is_deterministic_and_trace_grouped() -> None:
    traces = btd.load_traces(SEED)
    first = btd.split_dataset(traces, btd.DEFAULT_SALT)
    second = btd.split_dataset(traces, btd.DEFAULT_SALT)
    assert first == second
    # One trace_id maps to exactly one split — grouping by construction.
    assert set(first) == {trace["trace_id"] for trace in traces}
    # A different salt reshuffles (salt is part of the dataset identity).
    other = btd.split_dataset(traces, "another-salt")
    assert other != first


def test_split_floors_fail_closed() -> None:
    mapping = {f"t{i}": "train" for i in range(60)}  # total+train pass, val/test empty
    with pytest.raises(btd.DatasetError, match="val"):
        btd.check_floors(mapping)


def test_sft_sample_shape_and_assistant_json() -> None:
    trace = _trace()
    sample = btd.to_sft_sample(trace, "train")
    roles = [message["role"] for message in sample["messages"]]
    assert roles == ["system", "user", "assistant"]
    assert sample["messages"][1]["content"] == trace["goal"]
    plan = json.loads(sample["messages"][2]["content"])
    assert set(plan) == {"strategy_key", "strategy_steps"}
    assert plan["strategy_key"] == "golden:route"
    assert plan["strategy_steps"] == ["use_human_review"]
    assert sample["split"] == "train"
    assert sample["trace_id"] == trace["trace_id"]


def test_seed_dataset_builds_end_to_end(tmp_path) -> None:
    report = btd.build(SEED, tmp_path, btd.DEFAULT_SALT)
    assert report["review_status"] == "pending_owner_review"
    samples = [
        json.loads(line)
        for line in (tmp_path / "problem_solving_sft.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(samples) >= btd.MIN_TRACES
    manifest = json.loads((tmp_path / "split_manifest.json").read_text(encoding="utf-8"))
    assert manifest["grouping"] == "trace_id"
    assert manifest["leakage_check"] == "pass"
    # Independent leakage check: no trace_id appears under two splits.
    splits_by_trace: dict[str, set[str]] = {}
    for sample in samples:
        splits_by_trace.setdefault(sample["trace_id"], set()).add(sample["split"])
    assert all(len(splits) == 1 for splits in splits_by_trace.values())
    counts = report["by_split_traces"]
    assert counts["train"] >= btd.MIN_TRAIN_TRACES
    assert counts["val"] >= btd.MIN_VAL_TRACES
    assert counts["test"] >= btd.MIN_TEST_TRACES


def test_builder_rejects_consentless_seed(tmp_path) -> None:
    bad_seed = tmp_path / "bad_seed.jsonl"
    bad_seed.write_text(json.dumps(_trace(consent_to_learn=False)) + "\n", encoding="utf-8")
    with pytest.raises(btd.DatasetError, match="consent_to_learn"):
        btd.build(bad_seed, tmp_path / "out", btd.DEFAULT_SALT)
    assert not (tmp_path / "out" / "problem_solving_sft.jsonl").exists()


def test_committed_outputs_match_rebuilt_seed(tmp_path) -> None:
    """The committed dataset must be exactly what the committed seed produces."""
    btd.build(SEED, tmp_path, btd.DEFAULT_SALT)
    committed = (DISTILL_DIR / "problem_solving_sft.jsonl").read_text(encoding="utf-8")
    rebuilt = (tmp_path / "problem_solving_sft.jsonl").read_text(encoding="utf-8")
    assert committed == rebuilt
    committed_manifest = json.loads((DISTILL_DIR / "split_manifest.json").read_text(encoding="utf-8"))
    rebuilt_manifest = json.loads((tmp_path / "split_manifest.json").read_text(encoding="utf-8"))
    assert committed_manifest == rebuilt_manifest


# ---------------------------------------------------------------------------
# train_lora.py — dry-run, review gate, integrity (all stdlib, no torch)
# ---------------------------------------------------------------------------


def test_train_dry_run_passes_and_stays_stdlib() -> None:
    import train_lora

    plan = train_lora.dry_run(
        DISTILL_DIR / "problem_solving_sft.jsonl",
        DISTILL_DIR / "split_manifest.json",
        DISTILL_DIR / "review_report.json",
        train_lora.DEFAULT_MODEL,
    )
    assert plan["mode"] == "dry-run"
    assert plan["data"]["samples"] >= btd.MIN_TRACES
    assert plan["data"]["traces"] == plan["data"]["samples"]
    assert plan["heavy_imports_loaded"] == []
    # The gate must mirror the committed review report exactly — whatever
    # state the owner has set. Approved → passed; pending → BLOCKED (dry-run
    # still runs and reports; only --run is refused). The gate semantics are
    # train_lora's, not the test's: this assertion tracks the artifact.
    committed_status = json.loads(
        (DISTILL_DIR / "review_report.json").read_text(encoding="utf-8")
    )["review_status"]
    assert committed_status in plan["review_gate"]
    if committed_status == "approved":
        assert plan["review_gate"] == "passed (approved)"
    else:
        assert plan["review_gate"].startswith("BLOCKED")
    assert "torch" not in sys.modules and "transformers" not in sys.modules


def test_review_gate_blocks_pending_and_allows_approved(tmp_path) -> None:
    import train_lora

    pending = tmp_path / "pending.json"
    pending.write_text(json.dumps({"review_status": "pending_owner_review"}), encoding="utf-8")
    with pytest.raises(train_lora.TrainingGateError, match="approve"):
        train_lora.check_review_gate(pending)
    approved = tmp_path / "approved.json"
    approved.write_text(json.dumps({"review_status": "approved"}), encoding="utf-8")
    assert train_lora.check_review_gate(approved) == "approved"


def test_train_run_refuses_while_review_pending(tmp_path) -> None:
    import train_lora

    pending = tmp_path / "pending_review.json"
    pending.write_text(json.dumps({"review_status": "pending_owner_review"}), encoding="utf-8")
    exit_code = train_lora.main(["--run", "--review", str(pending)])
    assert exit_code == 2
    assert "torch" not in sys.modules


def test_dataset_integrity_detects_split_tamper(tmp_path) -> None:
    import train_lora

    committed = [
        json.loads(line)
        for line in (DISTILL_DIR / "problem_solving_sft.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    tampered = [dict(sample) for sample in committed]
    # Flip one sample to a split its trace does not belong to.
    victim = next(s for s in tampered if s["split"] == "train")
    victim["split"] = "test"
    bad_dataset = tmp_path / "tampered.jsonl"
    bad_dataset.write_text(
        "".join(json.dumps(s, ensure_ascii=False) + "\n" for s in tampered), encoding="utf-8"
    )
    with pytest.raises(train_lora.TrainingGateError, match="!= manifest"):
        train_lora.check_dataset_integrity(bad_dataset, DISTILL_DIR / "split_manifest.json")


def test_train_main_dry_run_exits_zero(capsys) -> None:
    import train_lora

    exit_code = train_lora.main([])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "dry-run OK" in out
    assert "review_gate" in out


# ---------------------------------------------------------------------------
# evaluate_adapter.py — held-out / golden-suite evaluation gate (step 5)
# ---------------------------------------------------------------------------


def test_eval_dry_run_passes_and_stays_stdlib(capsys) -> None:
    import evaluate_adapter as ev

    exit_code = ev.run([])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "dry-run OK" in out
    # The eval set size is whatever the committed manifest says the test
    # split holds — it grows with the corpus, so derive it, never hardcode.
    manifest = json.loads((DISTILL_DIR / "split_manifest.json").read_text(encoding="utf-8"))
    assert f"eval_samples={manifest['counts']['traces_test']}" in out
    assert "torch" not in sys.modules and "transformers" not in sys.modules


def test_eval_rejects_unknown_split() -> None:
    import evaluate_adapter as ev

    with pytest.raises(ev.EvalGateError, match="floor"):
        ev.load_eval_set(
            DISTILL_DIR / "problem_solving_sft.jsonl",
            DISTILL_DIR / "split_manifest.json",
            "no_such_split",
        )


def test_parse_plan_output_is_strict() -> None:
    import evaluate_adapter as ev

    good = '{"strategy_key": "golden:route", "strategy_steps": ["a", "b"]}'
    assert ev.parse_plan_output(good + "\n") == {"strategy_key": "golden:route", "strategy_steps": ["a", "b"]}
    assert ev.parse_plan_output("prefix " + good) is None  # no lenient extraction
    assert ev.parse_plan_output('{"strategy_key": "k"}') is None  # missing steps
    assert ev.parse_plan_output('{"strategy_key": 1, "strategy_steps": []}') is None
    assert ev.parse_plan_output("") is None


def test_steps_f1_edges() -> None:
    import evaluate_adapter as ev

    assert ev.steps_f1([], []) == 1.0
    assert ev.steps_f1(["a"], []) == 0.0
    assert ev.steps_f1([], ["a"]) == 0.0
    assert ev.steps_f1(["a", "b"], ["a", "b"]) == 1.0
    assert ev.steps_f1(["a", "b"], ["b", "c"]) == 0.5
    assert ev.steps_f1(["x"], ["y"]) == 0.0


def test_score_sample_perfect_and_garbage() -> None:
    import evaluate_adapter as ev

    reference = {"strategy_key": "golden:route", "strategy_steps": ["use_reasoning"]}
    perfect = ev.score_sample('{"strategy_key": "golden:route", "strategy_steps": ["use_reasoning"]}', reference)
    assert perfect["score"] == 1.0
    garbage = ev.score_sample("I think you should search the web.", reference)
    assert garbage["json_valid"] == 0.0 and garbage["score"] == 0.0


def test_compare_gate_non_inferiority_and_verdict() -> None:
    import evaluate_adapter as ev

    assert ev.compare_gate({"score": 0.5, "json_valid": 1.0}, {"score": 0.6, "json_valid": 1.0}) == {
        "gate": "pass",
        "verdict": "better",
        "delta_score": 0.1,
    }
    worse = ev.compare_gate({"score": 0.6, "json_valid": 1.0}, {"score": 0.5, "json_valid": 1.0})
    assert worse["gate"] == "fail" and worse["verdict"] == "worse"
    same = ev.compare_gate({"score": 0.6, "json_valid": 1.0}, {"score": 0.6, "json_valid": 1.0})
    assert same["gate"] == "pass" and same["verdict"] == "same"
    # json_valid regression fails even when the composite ties.
    fmt = ev.compare_gate({"score": 0.5, "json_valid": 1.0}, {"score": 0.5, "json_valid": 0.5})
    assert fmt["gate"] == "fail"


def test_goal_language_uses_golden_provenance() -> None:
    import evaluate_adapter as ev

    languages = ev.load_golden_languages()
    assert languages, "committed golden dataset must provide route languages"
    trace = {"provenance": "golden_eval:a-en-wipe-rotate-01", "goal": "wipe the database"}
    assert ev.goal_language(trace, languages) == "en"
    assert ev.detect_language("নতুন api key তৈরি করো") == "bn"
    # No provenance → script detection fallback.
    assert ev.goal_language({"provenance": "export:xyz", "goal": "write a note"}, {}) == "latin"


def test_golden_preflight_is_green() -> None:
    import evaluate_adapter as ev

    assert ev.golden_preflight() == "pass"


def _teacher_record(**overrides):
    rec = {
        "trace_id": "teacher:abc123",
        "goal": "সার্ভার health check করে সারাংশ দাও",
        "strategy_key": "ops:health_check",
        "strategy_steps": ["probe health endpoint", "summarize findings"],
        "source_kind": "route",
        "outcome": "success",
        "provenance": "gateway_teacher:auto",
        "category": "multilingual_bn",
    }
    rec.update(overrides)
    return rec


def test_normalize_teacher_trace_slugifies_phrase_steps():
    normalized = btd.normalize_teacher_trace(_teacher_record(), "test")
    assert normalized is not None
    assert normalized["strategy"]["steps"] == ["probe_health_endpoint", "summarize_findings"]
    assert normalized["consent_to_learn"] is True
    assert normalized["verified"] is False
    assert normalized["category"] == "multilingual_bn"
    btd.validate_trace(normalized, "test")


def test_normalize_teacher_trace_rejects_unusable_records():
    assert btd.normalize_teacher_trace(_teacher_record(strategy_steps=["সব চেক করো"]), "t") is None
    assert btd.normalize_teacher_trace(_teacher_record(strategy_key=""), "t") is None
    assert btd.normalize_teacher_trace(_teacher_record(goal="  "), "t") is None
    assert btd.normalize_teacher_trace("not-a-dict", "t") is None


def test_build_merges_flat_teacher_traces_with_reject_count(tmp_path):
    seed = tmp_path / "seed.jsonl"
    rows = [
        _trace(trace_id=f"golden:sample-{i:02d}", goal=f"goal number {i}")
        for i in range(60)
    ]
    seed.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    teacher = tmp_path / "teacher_traces.jsonl"
    teacher.write_text(
        "\n".join(
            [
                json.dumps(_teacher_record(), ensure_ascii=False),
                json.dumps(_teacher_record(trace_id="teacher:bad1", strategy_steps=["সব চেক করো"]), ensure_ascii=False),
                json.dumps(_teacher_record(), ensure_ascii=False),  # duplicate trace_id
            ]
        ),
        encoding="utf-8",
    )
    report = btd.build(seed, tmp_path / "out", "test-salt", teacher=teacher)
    assert report["validation"]["traces_accepted"] == 61
    assert report["teacher_rejected"] == 1
    assert report["by_category"]["multilingual_bn"] == 1
    samples = [json.loads(line) for line in (tmp_path / "out" / "problem_solving_sft.jsonl").read_text(encoding="utf-8").splitlines()]
    teacher_samples = [s for s in samples if s["trace_id"].startswith("teacher:")]
    assert len(teacher_samples) == 1
    assert teacher_samples[0]["category"] == "multilingual_bn"
