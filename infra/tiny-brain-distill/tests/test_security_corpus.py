"""Security-officer corpus applicability tests (issue #2373).

Verifies that the learned security knowledge actually applies:

- every ``security_knowledge.json`` surface is well-formed and its
  ``verify_ref`` points at a real test file in this repository;
- every ``security:*`` seed trace exists, matches the F2 fail-closed schema,
  and its strategy steps are exactly what the **live route planner**
  derives for that task (re-derived here — no hand-written steps);
- the SFT samples and split manifest carry every security trace, grouped
  into exactly one split (no leakage).

Stdlib + pytest only — no app/network imports (the planner module is
stdlib-only by design, same as the seed generator relies on).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
DISTILL_DIR = Path(__file__).resolve().parents[1]
for _p in (str(REPO_ROOT), str(DISTILL_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_trace_dataset as btd
from apps.core.services.brain.router import build_route_plan

KNOWLEDGE = DISTILL_DIR / "security_knowledge.json"
SEED = DISTILL_DIR / "traces_seed.jsonl"
SFT = DISTILL_DIR / "problem_solving_sft.jsonl"
MANIFEST = DISTILL_DIR / "split_manifest.json"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def _surfaces() -> list[dict]:
    data = json.loads(KNOWLEDGE.read_text(encoding="utf-8"))
    assert isinstance(data.get("surfaces"), list) and data["surfaces"]
    return data["surfaces"]


def _security_traces() -> dict[str, dict]:
    traces = {}
    for line in SEED.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        trace = json.loads(line)
        if trace["trace_id"].startswith("security:"):
            traces[trace["trace_id"]] = trace
    return traces


def test_security_knowledge_schema() -> None:
    """Corpus entries are complete, unique, and bounded (multi-use shape)."""
    seen: set[str] = set()
    for surface in _surfaces():
        sid = surface["id"]
        assert isinstance(sid, str) and ID_PATTERN.match(sid), f"bad surface id {sid!r}"
        assert sid not in seen, f"duplicate surface id {sid!r}"
        seen.add(sid)
        for field in ("area", "knowledge", "task", "verify_ref"):
            value = surface.get(field)
            assert isinstance(value, str) and value.strip(), f"{sid}: missing {field}"
        assert len(surface["task"]) <= btd.MAX_GOAL_CHARS, f"{sid}: task too long"
        assert len(sid) <= 64, f"{sid}: id too long"
    assert len(seen) >= 10, "security corpus must stay substantive (≥10 surfaces)"


def test_verify_refs_point_at_existing_tests() -> None:
    """Every knowledge claim is anchored to a real, existing test file."""
    for surface in _surfaces():
        ref = surface["verify_ref"].split("::")[0]
        path = REPO_ROOT / ref
        assert path.is_file(), f"{surface['id']}: verify_ref not found: {ref}"
        if path.suffix == ".py":
            # Syntax-check without importing (app deps may be absent offline).
            compile(path.read_text(encoding="utf-8"), str(path), "exec")


def test_corpus_plans_match_route_planner() -> None:
    """Each security trace's steps == live planner output for its task.

    This is the verification referenced by the traces themselves: re-derive
    every plan from ``build_route_plan`` and fail closed on any drift.
    """
    traces = _security_traces()
    surfaces = _surfaces()
    assert set(traces) == {f"security:{s['id']}" for s in surfaces}
    for surface in surfaces:
        trace = traces[f"security:{surface['id']}"]
        assert trace["goal"] == surface["task"]
        expected = build_route_plan(surface["task"])["strategy"]["steps"]
        assert trace["strategy"]["steps"] == list(expected), (
            f"{surface['id']}: seed steps drifted from the live route planner"
        )
        assert trace["strategy"]["key"] == "security:officer"
        assert trace["provenance"] == f"security_corpus:{surface['id']}"


def test_security_traces_pass_fail_closed_schema() -> None:
    """Security traces obey the same F2/dataset contract as every trace."""
    traces = _security_traces()
    assert traces, "seed must contain security:* traces"
    for where, trace in traces.items():
        btd.validate_trace(trace, where)
        assert trace["consent_to_learn"] is True
        assert trace["verified"] is False  # no fabricated turn verification
        assert trace["source_kind"] == "route"
        reference = trace["verification"]["reference"]
        assert reference.endswith("::test_corpus_plans_match_route_planner")


def test_sft_and_manifest_cover_security_traces() -> None:
    """Security knowledge flows through to SFT samples, grouped, no leakage."""
    security_ids = set(_security_traces())
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    mapping = manifest["trace_to_split"]
    assert security_ids <= set(mapping), "manifest missing security traces"
    samples = [
        json.loads(line)
        for line in SFT.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_id = {sample["trace_id"]: sample for sample in samples}
    assert security_ids <= set(by_id), "SFT missing security traces"
    for sid in security_ids:
        sample = by_id[sid]
        assert sample["split"] == mapping[sid], f"{sid}: SFT/manifest split mismatch"
        plan = json.loads(sample["messages"][2]["content"])
        assert plan["strategy_key"] == "security:officer"
    # One trace_id → one split (independent leakage check across SFT).
    splits: dict[str, set[str]] = {}
    for sample in samples:
        splits.setdefault(sample["trace_id"], set()).add(sample["split"])
    assert all(len(v) == 1 for v in splits.values())
