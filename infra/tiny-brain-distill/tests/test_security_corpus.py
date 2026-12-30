"""Knowledge-corpus applicability tests (issue #2373).

Verifies that the learned security + repo-ops knowledge actually applies:

- every ``*_knowledge.json`` corpus surface is well-formed and its
  ``verify_ref`` points at a real test file in this repository;
- every corpus seed trace (``security:*``, ``ops:*``, …) exists, matches the
  F2 fail-closed schema, and its strategy steps are exactly what the **live
  route planner** derives for that task (re-derived here — no hand-written
  steps);
- the SFT samples and split manifest carry every corpus trace, grouped into
  exactly one split (no leakage).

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

SEED = DISTILL_DIR / "traces_seed.jsonl"
SFT = DISTILL_DIR / "problem_solving_sft.jsonl"
MANIFEST = DISTILL_DIR / "split_manifest.json"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
REQUIRED_CORPUS_FIELDS = ("trace_prefix", "strategy_key", "verification_reference", "surfaces")


def _corpora() -> list[dict]:
    """All committed knowledge corpora, each with its declared metadata."""
    files = sorted(DISTILL_DIR.glob("*_knowledge.json"))
    assert files, "at least one *_knowledge.json corpus must exist"
    corpora = []
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["_file"] = path.name
        corpora.append(data)
    return corpora


def _corpus_traces() -> dict[str, dict]:
    """Every seed trace whose id starts with a corpus-declared prefix."""
    prefixes = tuple(corpus["trace_prefix"] for corpus in _corpora())
    traces = {}
    for line in SEED.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        trace = json.loads(line)
        if trace["trace_id"].startswith(prefixes):
            traces[trace["trace_id"]] = trace
    return traces


def test_knowledge_corpora_schema() -> None:
    """Corpus entries are complete, unique, bounded, and multi-corpus safe."""
    seen_prefixes: set[str] = set()
    seen_ids: set[str] = set()
    for corpus in _corpora():
        for field in REQUIRED_CORPUS_FIELDS:
            assert field in corpus, f"{corpus['_file']}: missing {field}"
        prefix = corpus["trace_prefix"]
        assert isinstance(prefix, str) and prefix.endswith(":"), f"{corpus['_file']}: bad prefix"
        assert prefix not in seen_prefixes, f"duplicate trace_prefix {prefix!r}"
        seen_prefixes.add(prefix)
        for field in ("strategy_key", "verification_reference"):
            value = corpus[field]
            assert isinstance(value, str) and value.strip(), f"{corpus['_file']}: bad {field}"
        assert len(corpus["strategy_key"]) <= btd.MAX_STRATEGY_KEY
        surfaces = corpus["surfaces"]
        assert isinstance(surfaces, list) and len(surfaces) >= 8, (
            f"{corpus['_file']}: corpus must stay substantive (≥8 surfaces)"
        )
        for surface in surfaces:
            sid = surface["id"]
            assert isinstance(sid, str) and ID_PATTERN.match(sid), f"bad surface id {sid!r}"
            trace_id = f"{prefix}{sid}"
            assert trace_id not in seen_ids, f"duplicate trace id {trace_id!r}"
            seen_ids.add(trace_id)
            for field in ("area", "knowledge", "task", "verify_ref"):
                value = surface.get(field)
                assert isinstance(value, str) and value.strip(), f"{sid}: missing {field}"
            assert len(surface["task"]) <= btd.MAX_GOAL_CHARS, f"{sid}: task too long"
            assert len(trace_id) <= btd.MAX_TRACE_ID_CHARS, f"{sid}: trace_id too long"


def test_verify_refs_point_at_existing_tests() -> None:
    """Every knowledge claim is anchored to a real, existing test file.

    Reports *all* broken anchors in one run instead of stopping at the first
    one (#3130 lesson: a multi-file test consolidation left 21 of 26 surfaces
    unchecked because the loop asserted on the first missing ref only).
    """
    broken: list[str] = []
    for corpus in _corpora():
        for surface in corpus["surfaces"]:
            ref = surface["verify_ref"].split("::")[0]
            path = REPO_ROOT / ref
            if not path.is_file():
                broken.append(f"{corpus['_file']}#{surface['id']}: verify_ref not found: {ref}")
                continue
            if path.suffix == ".py":
                # Syntax-check without importing (app deps may be absent offline).
                try:
                    compile(path.read_text(encoding="utf-8"), str(path), "exec")
                except SyntaxError as exc:
                    broken.append(f"{corpus['_file']}#{surface['id']}: syntax error in {ref}: {exc}")
    assert not broken, (
        f"{len(broken)} broken verify_ref anchor(s) — fix every one before merging:\n"
        + "\n".join(broken)
    )


def test_corpus_plans_match_route_planner() -> None:
    """Each corpus trace's steps == live planner output for its task.

    This is the verification referenced by the traces themselves: re-derive
    every plan from ``build_route_plan`` and fail closed on any drift.
    """
    traces = _corpus_traces()
    expected_ids: set[str] = set()
    for corpus in _corpora():
        prefix = corpus["trace_prefix"]
        for surface in corpus["surfaces"]:
            trace_id = f"{prefix}{surface['id']}"
            expected_ids.add(trace_id)
            assert trace_id in traces, f"seed missing corpus trace {trace_id}"
            trace = traces[trace_id]
            assert trace["goal"] == surface["task"]
            expected = build_route_plan(surface["task"])["strategy"]["steps"]
            assert trace["strategy"]["steps"] == list(expected), (
                f"{trace_id}: seed steps drifted from the live route planner"
            )
            assert trace["strategy"]["key"] == corpus["strategy_key"]
            assert trace["provenance"] == f"{prefix.rstrip(':')}_corpus:{surface['id']}"
            assert trace["verification"]["reference"] == corpus["verification_reference"]
    assert set(traces) == expected_ids, "seed has corpus traces without a corpus surface"


def test_corpus_traces_pass_fail_closed_schema() -> None:
    """Corpus traces obey the same F2/dataset contract as every trace."""
    traces = _corpus_traces()
    assert traces, "seed must contain corpus traces (security:/ops:/…)"
    for where, trace in traces.items():
        btd.validate_trace(trace, where)
        assert trace["consent_to_learn"] is True
        assert trace["verified"] is False  # no fabricated turn verification
        assert trace["source_kind"] == "route"
        reference = trace["verification"]["reference"]
        assert reference.endswith("::test_corpus_plans_match_route_planner")


def test_sft_and_manifest_cover_corpus_traces() -> None:
    """Corpus knowledge flows through to SFT samples, grouped, no leakage."""
    corpus_ids = set(_corpus_traces())
    keys = {
        trace["trace_id"]: trace["strategy"]["key"] for trace in _corpus_traces().values()
    }
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    mapping = manifest["trace_to_split"]
    assert corpus_ids <= set(mapping), "manifest missing corpus traces"
    samples = [
        json.loads(line)
        for line in SFT.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_id = {sample["trace_id"]: sample for sample in samples}
    assert corpus_ids <= set(by_id), "SFT missing corpus traces"
    for sid in corpus_ids:
        sample = by_id[sid]
        assert sample["split"] == mapping[sid], f"{sid}: SFT/manifest split mismatch"
        plan = json.loads(sample["messages"][2]["content"])
        assert plan["strategy_key"] == keys[sid]
    # One trace_id → one split (independent leakage check across SFT).
    splits: dict[str, set[str]] = {}
    for sample in samples:
        splits.setdefault(sample["trace_id"], set()).add(sample["split"])
    assert all(len(v) == 1 for v in splits.values())
