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
    raise SystemExit(main())
