"""Seed trace generator — golden eval cases → F2-shaped Problem-Solving traces.

বাংলা: issue #4-এর training ladder ধাপ ৪ (distill)। নিজের golden suite
(``config/brain_golden_evals.jsonl``) থেকে license-safe seed traces তৈরি
করে ``traces_seed.jsonl``-এ লেখে — route ও dynamic_plan cases থেকে
goal→plan traces (outcome_eval cases goal→plan trace দেয় না, সেগুলো
contract-freeze; boundary README-তে)।

প্রতিটি trace:
- ``outcome="success"`` + ``verified=false`` — planning turn টি frozen
  golden contract পাস করেছে (suite-verified), কোনো execution হয় নি;
  turn verification-এর দাবি করা হয় না (F2 contract)।
- ``provenance="golden_eval:<case_id>"`` + ``verification.kind="test"`` —
  যে test এই plan-টা যাচাই করেছে তার reference।

Golden gate embedded: কোনো case fail করলে seed লেখা হয় না (exit 1)।
প্রতিটি training step golden suite দিয়ে pass করতে হবে (ladder শর্ত)।

Security-officer stage (issue #2373): golden gate-পরে ``security_knowledge.json``
(corpus — deep codebase-র security/anti-hacking surfaces) থেকে ``security:*``
traces যোগ হয়। প্রতিটির strategy steps সরাসরি live route planner
(``build_route_plan``) দিয়ে derive হয় — কোনো ধাপ হাতে বানানো নয়;
``tests/test_security_corpus.py`` ঐ plans আবার derive করে মিলিয়ে দেখে।
Outcome/verification একই F2 সততা-সীমা মেনে চলে (suite-verified planning turn,
``verified=false``)।

Pipeline-operator stage (issue #4): একই pattern-এ ``pipeline_knowledge.json``
থেকে ``pipeline:*`` traces — keyless CI/tool-use knowledge (guard execution,
merge safety, learning pipeline); steps আবারই live route planner থেকে,
verification ``tests/test_pipeline_corpus.py``।

CLI: ``python infra/tiny-brain-distill/make_seed_traces.py``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
APPS_ROOT = REPO_ROOT / "apps"
BRAIN_ROOT = APPS_ROOT / "core" / "services" / "brain"
for _p in (str(REPO_ROOT), str(APPS_ROOT), str(BRAIN_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from apps.core.services.brain.golden_eval import (
    _build_plan_kwargs,
    build_route_plan,
    evaluate_case,
    load_cases,
)

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE / "traces_seed.jsonl"
SECURITY_KNOWLEDGE = HERE / "security_knowledge.json"
SECURITY_STRATEGY_KEY = "security:officer"
SECURITY_VERIFICATION_REF = (
    "infra/tiny-brain-distill/tests/"
    "test_security_corpus.py::test_corpus_plans_match_route_planner"
)
# Pipeline-operator corpus: CI/tool-use knowledge (issue #4 ladder — keyless
# repo operations). Same multi-use pattern as the security corpus.
PIPELINE_KNOWLEDGE = HERE / "pipeline_knowledge.json"
PIPELINE_STRATEGY_KEY = "pipeline:operator"
PIPELINE_VERIFICATION_REF = (
    "infra/tiny-brain-distill/tests/"
    "test_pipeline_corpus.py::test_corpus_plans_match_route_planner"
)


def trace_from_route_case(case: dict[str, Any]) -> dict[str, Any]:
    plan = build_route_plan(case["task"])
    return {
        "trace_id": f"golden:{case['id']}",
        "goal": case["task"],
        "strategy": {"key": "golden:route", "steps": list(plan["strategy"]["steps"])},
        "outcome": "success",
        "consent_to_learn": True,
        "verified": False,
        "source_kind": "route",
        "provenance": f"golden_eval:{case['id']}",
        "verification": {"kind": "test", "reference": f"golden_eval:{case['id']}"},
    }


def trace_from_plan_case(case: dict[str, Any]) -> dict[str, Any]:
    from core.services.brain.brain_dynamic_planner import build_dynamic_plan

    plan = build_dynamic_plan(**_build_plan_kwargs(case["input"]))
    return {
        "trace_id": f"golden:{case['id']}",
        "goal": case["input"]["goal"],
        "strategy": {
            "key": "golden:dynamic_plan",
            "steps": [step.capability_name for step in plan.steps],
        },
        "outcome": "success",
        "consent_to_learn": True,
        "verified": False,
        "source_kind": "dynamic_plan",
        "provenance": f"golden_eval:{case['id']}",
        "verification": {"kind": "test", "reference": f"golden_eval:{case['id']}"},
    }


def load_security_surfaces() -> list[dict[str, Any]]:
    """Load the security-officer knowledge corpus (committed, required)."""
    if not SECURITY_KNOWLEDGE.is_file():
        raise SystemExit(f"security knowledge corpus not found: {SECURITY_KNOWLEDGE}")
    data = json.loads(SECURITY_KNOWLEDGE.read_text(encoding="utf-8"))
    surfaces = data.get("surfaces")
    if not isinstance(surfaces, list) or not surfaces:
        raise SystemExit("security knowledge corpus must carry a non-empty 'surfaces' list")
    return surfaces


def trace_from_security_surface(surface: dict[str, Any]) -> dict[str, Any]:
    """Knowledge surface → goal→plan trace via the live route planner.

    The steps come from ``build_route_plan`` (same function the golden route
    cases use) — never hand-written — so ``test_security_corpus.py`` can
    re-derive and check them. Verification reference points at that corpus
    test; ``verified`` stays false (F2: no fabricated turn verification).
    """
    task = surface.get("task")
    surface_id = surface.get("id")
    if not isinstance(surface_id, str) or not surface_id:
        raise SystemExit("security knowledge surface needs a non-empty 'id'")
    if not isinstance(task, str) or not task.strip():
        raise SystemExit(f"security knowledge surface {surface_id!r} needs a 'task'")
    plan = build_route_plan(task)
    return {
        "trace_id": f"security:{surface_id}",
        "goal": task,
        "strategy": {
            "key": SECURITY_STRATEGY_KEY,
            "steps": list(plan["strategy"]["steps"]),
        },
        "outcome": "success",
        "consent_to_learn": True,
        "verified": False,
        "source_kind": "route",
        "provenance": f"security_corpus:{surface_id}",
        "verification": {"kind": "test", "reference": SECURITY_VERIFICATION_REF},
    }


def load_pipeline_surfaces() -> list[dict[str, Any]]:
    """Load the pipeline-operator knowledge corpus (committed, required)."""
    if not PIPELINE_KNOWLEDGE.is_file():
        raise SystemExit(f"pipeline knowledge corpus not found: {PIPELINE_KNOWLEDGE}")
    data = json.loads(PIPELINE_KNOWLEDGE.read_text(encoding="utf-8"))
    surfaces = data.get("surfaces")
    if not isinstance(surfaces, list) or not surfaces:
        raise SystemExit("pipeline knowledge corpus must carry a non-empty 'surfaces' list")
    return surfaces


def trace_from_pipeline_surface(surface: dict[str, Any]) -> dict[str, Any]:
    """Knowledge surface → goal→plan trace via the live route planner.

    Same contract as ``trace_from_security_surface``: steps come from
    ``build_route_plan`` (never hand-written) so ``test_pipeline_corpus.py``
    can re-derive and check them; ``verified`` stays false (F2 honesty).
    """
    task = surface.get("task")
    surface_id = surface.get("id")
    if not isinstance(surface_id, str) or not surface_id:
        raise SystemExit("pipeline knowledge surface needs a non-empty 'id'")
    if not isinstance(task, str) or not task.strip():
        raise SystemExit(f"pipeline knowledge surface {surface_id!r} needs a 'task'")
    plan = build_route_plan(task)
    return {
        "trace_id": f"pipeline:{surface_id}",
        "goal": task,
        "strategy": {
            "key": PIPELINE_STRATEGY_KEY,
            "steps": list(plan["strategy"]["steps"]),
        },
        "outcome": "success",
        "consent_to_learn": True,
        "verified": False,
        "source_kind": "route",
        "provenance": f"pipeline_corpus:{surface_id}",
        "verification": {"kind": "test", "reference": PIPELINE_VERIFICATION_REF},
    }


def build_seed(out_path: Path) -> dict[str, int]:
    """Run the golden gate, then write deterministic seed traces."""
    cases = load_cases()
    failures = [case["id"] for case in cases if evaluate_case(case)]
    if failures:
        raise SystemExit(f"golden gate failed for {len(failures)} case(s): {failures[:5]}")
    traces: list[dict[str, Any]] = []
    for case in cases:
        if case["kind"] == "route":
            traces.append(trace_from_route_case(case))
        elif case["kind"] == "dynamic_plan":
            traces.append(trace_from_plan_case(case))
        # outcome_eval / goal_contract cases are contract freezes, not
        # goal→plan problem-solving traces — deliberately skipped.
    # Security-officer corpus: knowledge surfaces → planner-derived traces.
    traces.extend(trace_from_security_surface(s) for s in load_security_surfaces())
    # Pipeline-operator corpus: CI/tool-use knowledge → planner-derived traces.
    traces.extend(trace_from_pipeline_surface(s) for s in load_pipeline_surfaces())
    traces.sort(key=lambda trace: trace["trace_id"])
    out_path.write_text(
        "".join(json.dumps(trace, ensure_ascii=False) + "\n" for trace in traces),
        encoding="utf-8",
    )
    by_kind: dict[str, int] = {}
    for trace in traces:
        by_kind[trace["source_kind"]] = by_kind.get(trace["source_kind"], 0) + 1
    return {"total": len(traces), **by_kind}


def main(argv: list[str] | None = None) -> int:
    out = Path(argv[0]) if argv else DEFAULT_OUT
    counts = build_seed(out)
    print(
        f"seed traces={counts['total']} "
        f"(route={counts.get('route', 0)}, dynamic_plan={counts.get('dynamic_plan', 0)}) "
        f"-> {out}"
    )
    return 0

if __name__ == "__main__":
    # argv[0] = optional output path (main() already accepts it; forwarding
    # lets tests regenerate to a temp file instead of the committed seed).
    raise SystemExit(main(sys.argv[1:]))
