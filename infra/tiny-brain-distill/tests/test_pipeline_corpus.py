"""Pipeline-operator corpus applicability + keyless-training tests (issue #4).

Verifies that the learned pipeline/tool-use knowledge actually applies:

- every ``pipeline_knowledge.json`` surface is well-formed and its
  ``verify_ref`` points at a real test in this repository (or at one of
  this module's own anchor tests);
- every ``pipeline:*`` seed trace exists, matches the F2 fail-closed
  schema, and its strategy steps are exactly what the **live route
  planner** derives for that task (re-derived here — no hand-written
  steps);
- the SFT samples and split manifest carry every pipeline trace, grouped
  into exactly one split (no leakage);
- the committed seed is byte-identical to a fresh ``make_seed_traces``
  regeneration (golden gate + both knowledge stages exercised end to
  end — drift fails closed);
- the whole tiny-brain training path stays **keyless**: no LLM SDK
  imports and no ``*_API_KEY`` environment reads in the five training
  scripts (``app.py`` provider-health probes are documented as separate).

Stdlib + pytest only for the planner checks; the regeneration test shells
out to the seed generator (same environment the dataset tests need).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DISTILL_DIR = Path(__file__).resolve().parents[1]
for _p in (str(REPO_ROOT), str(DISTILL_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_trace_dataset as btd
from apps.core.services.brain.router import build_route_plan

KNOWLEDGE = DISTILL_DIR / "pipeline_knowledge.json"
SEED = DISTILL_DIR / "traces_seed.jsonl"
SFT = DISTILL_DIR / "problem_solving_sft.jsonl"
MANIFEST = DISTILL_DIR / "split_manifest.json"
MAKE_SEED = DISTILL_DIR / "make_seed_traces.py"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")

#: Training-path scripts that must stay keyless (issue #4 — no external
#: AI/API key dependency). ``app.py`` is deliberately excluded: its
#: provider-health probes read keys but never participate in training.
KEYLESS_TRAINING_FILES = (
    REPO_ROOT / "infra" / "hf-tiny-brain-space" / "tiny_brain.py",
    DISTILL_DIR / "make_seed_traces.py",
    DISTILL_DIR / "build_trace_dataset.py",
    DISTILL_DIR / "train_lora.py",
    DISTILL_DIR / "evaluate_adapter.py",
)
LLM_SDK_IMPORTS = (
    "openai",
    "anthropic",
    "google.generativeai",
    "groq",
    "cohere",
    "together",
    "mistralai",
    "litellm",
)
API_KEY_ENV_READ = re.compile(
    r"""(?:getenv|environ(?:\.get|\s*\[))\s*\(?\s*["'][A-Z0-9_]*API_KEY"""
)


def _surfaces() -> list[dict]:
    data = json.loads(KNOWLEDGE.read_text(encoding="utf-8"))
    assert isinstance(data.get("surfaces"), list) and data["surfaces"]
    return data["surfaces"]


def _pipeline_traces() -> dict[str, dict]:
    traces = {}
    for line in SEED.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        trace = json.loads(line)
        if trace["trace_id"].startswith("pipeline:"):
            traces[trace["trace_id"]] = trace
    return traces


def test_pipeline_knowledge_schema() -> None:
    """The corpus is substantive, unique-id'd and within F2 bounds."""
    seen: set[str] = set()
    for surface in _surfaces():
        sid = surface.get("id")
        assert isinstance(sid, str) and ID_PATTERN.match(sid), f"bad surface id {sid!r}"
        assert sid not in seen, f"duplicate surface id {sid!r}"
        seen.add(sid)
        for field in ("area", "knowledge", "task", "verify_ref"):
            value = surface.get(field)
            assert isinstance(value, str) and value.strip(), f"{sid}: missing {field}"
        assert len(surface["task"]) <= btd.MAX_GOAL_CHARS, f"{sid}: task too long"
        assert len(sid) <= 64, f"{sid}: id too long"
    assert len(seen) >= 10, "pipeline corpus must stay substantive (≥10 surfaces)"


def test_verify_refs_point_at_existing_tests() -> None:
    """Every knowledge claim is anchored to a real, existing test."""
    for surface in _surfaces():
        ref = surface["verify_ref"].split("::")[0]
        path = REPO_ROOT / ref
        assert path.is_file(), f"{surface['id']}: verify_ref not found: {ref}"
        if path.suffix == ".py":
            # Syntax-check without importing (app deps may be absent offline).
            compile(path.read_text(encoding="utf-8"), str(path), "exec")


def test_corpus_plans_match_route_planner() -> None:
    """Applicability: re-derive every plan from the live route planner.

    This is the verification the traces themselves reference — if the
    planner drifts from the committed steps, this fails closed.
    """
    surfaces = _surfaces()
    traces = _pipeline_traces()
    assert set(traces) == {f"pipeline:{s['id']}" for s in surfaces}
    for surface in surfaces:
        trace = traces[f"pipeline:{surface['id']}"]
        assert trace["goal"] == surface["task"]
        expected = build_route_plan(surface["task"])
        assert trace["strategy"]["steps"] == list(expected["strategy"]["steps"]), (
            f"{surface['id']}: seed steps drifted from live route planner"
        )
        assert trace["strategy"]["key"] == "pipeline:operator"
        assert trace["provenance"] == f"pipeline_corpus:{surface['id']}"


def test_pipeline_traces_pass_fail_closed_schema() -> None:
    """F2 honesty: consent yes, fabricated verification no."""
    traces = _pipeline_traces()
    assert traces, "seed must contain pipeline:* traces"
    for trace in traces.values():
        assert trace["consent_to_learn"] is True
        assert trace["verified"] is False  # no fabricated turn verification
        assert trace["source_kind"] == "route"
        reference = trace["verification"]["reference"]
        assert reference.endswith("::test_corpus_plans_match_route_planner")


def test_sft_and_manifest_cover_pipeline_traces() -> None:
    """Every pipeline trace reaches the SFT set and exactly one split."""
    pipeline_ids = set(_pipeline_traces())
    mapping = json.loads(MANIFEST.read_text(encoding="utf-8"))["trace_to_split"]
    assert pipeline_ids <= set(mapping), "manifest missing pipeline traces"
    samples = [
        json.loads(line)
        for line in SFT.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_id = {sample["trace_id"]: sample for sample in samples}
    assert pipeline_ids <= set(by_id), "SFT missing pipeline traces"
    for sid in pipeline_ids:
        sample = by_id[sid]
        plan = json.loads(sample["messages"][2]["content"])
        assert plan["strategy_key"] == "pipeline:operator"
        assert sample["split"] == mapping[sid], f"{sid}: SFT/manifest split mismatch"
    # One trace_id → one split (independent leakage check across SFT).
    splits: dict[str, set[str]] = {}
    for sample in samples:
        splits.setdefault(sample["trace_id"], set()).add(sample["split"])
    assert all(len(v) == 1 for v in splits.values())


def test_seed_regeneration_matches_committed(tmp_path: Path) -> None:
    """Golden gate + knowledge stages rebuild the committed seed exactly.

    ``make_seed_traces.py`` fails closed (exit 1) when any golden case
    fails, so a zero exit plus byte-identical output proves the whole
    seed pipeline — golden gate, security stage, pipeline stage — still
    reproduces exactly what training consumes.
    """
    out = tmp_path / "traces_seed.jsonl"
    result = subprocess.run(  # noqa: S603 - static argv, repo-local script
        [sys.executable, str(MAKE_SEED), str(out)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, (
        f"seed regeneration failed rc={result.returncode}: {result.stderr[-800:]}"
    )
    rebuilt = out.read_text(encoding="utf-8")
    committed = SEED.read_text(encoding="utf-8")
    assert rebuilt == committed, (
        "committed seed drifted from a fresh regeneration "
        "(golden gate or a knowledge stage changed — rebuild and review)"
    )
    trace_ids = [json.loads(line)["trace_id"] for line in committed.splitlines() if line.strip()]
    assert any(tid.startswith("pipeline:") for tid in trace_ids)
    assert any(tid.startswith("security:") for tid in trace_ids)
    assert any(tid.startswith("golden:") for tid in trace_ids)


def test_training_path_is_keyless() -> None:
    """No external AI/API key dependency anywhere on the training path.

    The whole point of the tiny-brain ladder: intelligence that keeps the
    project running when every outside key is revoked. ``app.py``'s
    provider-health probes are the documented exception — they are not
    part of training and never gate it.
    """
    for path in KEYLESS_TRAINING_FILES:
        assert path.is_file(), f"missing training file: {path}"
        source = path.read_text(encoding="utf-8")
        compile(source, str(path), "exec")
        for sdk in LLM_SDK_IMPORTS:
            pattern = re.compile(
                rf"^\s*(?:import|from)\s+{re.escape(sdk)}\b", re.MULTILINE
            )
            assert not pattern.search(source), f"{path.name}: LLM SDK import: {sdk}"
        match = API_KEY_ENV_READ.search(source)
        assert match is None, f"{path.name}: API-key env read: {match.group(0)!r}"
