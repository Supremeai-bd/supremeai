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

Knowledge-corpus stage (issue #2373): golden gate-পরে ``*_knowledge.json``
corpora (``security_knowledge.json`` — anti-hacking surfaces,
``repo_ops_knowledge.json`` — claim/CI/boundary/sync ops) থেকে
``<prefix>*`` traces যোগ হয়। প্রতিটির strategy steps সরাসরি live route
planner (``build_route_plan``) দিয়ে derive হয় — কোনো ধাপ হাতে বানানো নয়;
``tests/test_security_corpus.py`` ঐ plans আবার derive করে মিলিয়ে দেখে।
Outcome/verification একই F2 সততা-সীমা মেনে চলে (suite-verified planning turn,
``verified=false``)। প্রতিটি corpus নিজের ``trace_prefix``/``strategy_key``/
``verification_reference`` declare করে — generator ও test দুটোই সেটা থেকেই পড়ে।

Failure feedback loop (issue #2373): ``failure_traces.jsonl``-এ জমা
সংশোধিত traces (``failure:*``) থাকলে সেগুলোও seed-এ যোগ হয় —
``ingest_failure_trace.py`` fail-closed validate করে, খালি intake = no-op।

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
from ingest_failure_trace import load_failure_traces

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE / "traces_seed.jsonl"
#: Every knowledge corpus file declares trace_prefix/strategy_key/
#: verification_reference + surfaces; the generator globs them all.
CORPUS_GLOB = "*_knowledge.json"
CORPUS_REQUIRED_FIELDS = ("trace_prefix", "strategy_key", "verification_reference", "surfaces")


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


def load_knowledge_corpora() -> list[dict[str, Any]]:
    """Load every committed ``*_knowledge.json`` corpus (required, validated)."""
    files = sorted(HERE.glob(CORPUS_GLOB))
    if not files:
        raise SystemExit(f"no knowledge corpus files ({CORPUS_GLOB}) in {HERE}")
    corpora: list[dict[str, Any]] = []
    seen_prefixes: set[str] = set()
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        for field in CORPUS_REQUIRED_FIELDS:
            if field not in data:
                raise SystemExit(f"{path.name}: missing required field {field!r}")
        prefix = data["trace_prefix"]
        if not isinstance(prefix, str) or not prefix.endswith(":"):
            raise SystemExit(f"{path.name}: trace_prefix must end with ':'")
        if prefix in seen_prefixes:
            raise SystemExit(f"{path.name}: duplicate trace_prefix {prefix!r}")
        seen_prefixes.add(prefix)
        if not isinstance(data["surfaces"], list) or not data["surfaces"]:
            raise SystemExit(f"{path.name}: 'surfaces' must be a non-empty list")
        data["_file"] = path.name
        corpora.append(data)
    return corpora


def trace_from_knowledge_surface(
    surface: dict[str, Any], corpus: dict[str, Any]
) -> dict[str, Any]:
    """Knowledge surface → goal→plan trace via the live route planner.

    The steps come from ``build_route_plan`` (same function the golden route
    cases use) — never hand-written — so ``test_security_corpus.py`` can
    re-derive and check them. The corpus declares its own trace prefix,
    strategy key, and verification reference; ``verified`` stays false
    (F2: no fabricated turn verification).
    """
    prefix: str = corpus["trace_prefix"]
    surface_id = surface.get("id")
    task = surface.get("task")
    if not isinstance(surface_id, str) or not surface_id:
        raise SystemExit(f"{corpus['_file']}: surface needs a non-empty 'id'")
    if not isinstance(task, str) or not task.strip():
        raise SystemExit(f"{corpus['_file']}: surface {surface_id!r} needs a 'task'")
    plan = build_route_plan(task)
    return {
        "trace_id": f"{prefix}{surface_id}",
        "goal": task,
        "strategy": {
            "key": corpus["strategy_key"],
            "steps": list(plan["strategy"]["steps"]),
        },
        "outcome": "success",
        "consent_to_learn": True,
        "verified": False,
        "source_kind": "route",
        "provenance": f"{prefix.rstrip(':')}_corpus:{surface_id}",
        "verification": {"kind": "test", "reference": corpus["verification_reference"]},
    }


SECURITY_LANE_SEED = REPO_ROOT / "infra" / "tiny-brain-security-lane" / "traces_seed.jsonl"


def build_seed(out_path: Path, *, include_security_lane: bool = False) -> dict[str, int]:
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
    # Knowledge corpora: surfaces → planner-derived traces.
    for corpus in load_knowledge_corpora():
        traces.extend(
            trace_from_knowledge_surface(surface, corpus)
            for surface in corpus["surfaces"]
        )
    # বাংলা মন্তব্য: unified Colab ট্রেনিংয়ের জন্য চাইলে security-lane-এর seed traces মার্জ করা যায়
    if include_security_lane and SECURITY_LANE_SEED.is_file():
        seen_ids = {t["trace_id"] for t in traces}
        for line in SECURITY_LANE_SEED.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if item.get("trace_id") not in seen_ids:
                traces.append(item)
                seen_ids.add(item["trace_id"])
    # Failure-loop intake: owner-curated corrected traces from live use
    # (validated fail-closed by ingest_failure_trace; empty intake = no-op).
    traces.extend(load_failure_traces())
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
    args = list(argv or [])
    include_security_lane = "--include-security-lane" in args
    positional = [a for a in args if a != "--include-security-lane"]
    out = Path(positional[0]) if positional else DEFAULT_OUT
    counts = build_seed(out, include_security_lane=include_security_lane)
    print(
        f"seed traces={counts['total']} "
        f"(route={counts.get('route', 0)}, dynamic_plan={counts.get('dynamic_plan', 0)}) "
        f"-> {out}"
    )
    return 0

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
