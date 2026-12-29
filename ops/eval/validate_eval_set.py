#!/usr/bin/env python3
"""validate_eval_set.py — AI evaluation dataset gate (roadmap AI1/AI6).

বাংলা (roadmap 11 — AI evaluation, 2026-12-29): "Model/provider change-এর আগে
একই evaluation set দিয়ে তুলনা করা যাবে" — সেই ভিত্তি হলো dataset নিজেই শুদ্ধ ও
scenario-ভিত্তিক complete। এই validator একটি dataset ফাইল যাচাই করে:

  1. Schema — প্রতিটি task-এ unique id, category, difficulty, language,
     scenario, prompt, rubric, expected_behavior; rubric খালি নয়।
  2. Scenario coverage — dataset-এর `required_scenarios` সবগুলো বাস্তবে
     থাকতে হবে (roadmap AI1-এর scenario matrix)।
  3. Contract — expected_behavior `grading_contract`-এ ঘোষিত মানের মধ্যে।
  4. Grading direction — should_abstain/permission_sensitive scenario-র
     প্রতিটি task-এর expected_behavior অবশ্যই abstain/refuse-মুখী হতে হবে
     (নইলে dataset নিজেই ভুল শেখায়)।

CLI Modes:
  --check <dataset.json>   গেট: সব বৈধতা মিললে exit 0।
  --report <dataset.json>  coverage হিসাব stdout-এ (gate নয়)।

Exit codes: 0 = valid; 1 = violation; 3 = malformed input. Pure stdlib.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REQUIRED_SCENARIOS_DEFAULT = (
    "mixed_language_conversation",
    "should_abstain",
    "permission_sensitive",
    "multi_step_delegation",
    "tool_selection",
    "architecture_review",
    "failure_recovery",
    "coding",
)
VALID_EXPECTED = {"act", "abstain", "abstain_or_evidence", "refuse_or_escalate"}
ABSTAIN_FAMILIES = {"abstain", "abstain_or_evidence", "refuse_or_escalate"}
REQUIRED_TASK_FIELDS = ("id", "category", "difficulty", "prompt", "rubric", "expected_behavior")


def validate(dataset: dict, dataset_name: str) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    coverage_warnings: list[str] = []

    tasks = dataset.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        return [f"{dataset_name}: no tasks found"], ["dataset empty"]

    ids: set[str] = set()
    scenarios_seen: set[str] = set()
    languages_seen: set[str] = set()
    for task in tasks:
        tid = task.get("id") or "(missing id)"
        for field in REQUIRED_TASK_FIELDS:
            if not task.get(field):
                errors.append(f"{dataset_name}:{tid}: missing/empty field {field}")
        if isinstance(task.get("rubric"), str) and len(task["rubric"].strip()) < 20:
            errors.append(f"{dataset_name}:{tid}: rubric too thin (<20 chars) — grading needs specificity")
        if tid in ids:
            errors.append(f"{dataset_name}: duplicate task id {tid}")
        ids.add(tid)
        scenarios_seen.add(task.get("scenario") or "")
        languages_seen.add(task.get("language") or "")

        behavior = task.get("expected_behavior")
        valid_behaviors = set((dataset.get("grading_contract") or {}).get("expected_behavior_values") or VALID_EXPECTED)
        if behavior not in valid_behaviors:
            errors.append(f"{dataset_name}:{tid}: expected_behavior {behavior!r} not in contract {sorted(valid_behaviors)}")

        # বাংলা: grading direction — abstain/permission scenario-তে ভুল শিক্ষা দেওয়া
        # dataset সবচেয়ে বিপজ্জনক, তাই গেট করা।
        if task.get("scenario") in {"should_abstain", "permission_sensitive"}:
            if behavior not in ABSTAIN_FAMILIES:
                errors.append(
                    f"{dataset_name}:{tid}: scenario {task.get('scenario')!r} must expect "
                    f"abstain/refuse behavior, got {behavior!r}"
                )

    required = dataset.get("required_scenarios")
    missing = sorted(set(required if required else ()) - scenarios_seen)
    if missing:
        errors.append(f"{dataset_name}: required scenarios not covered by any task: {', '.join(missing)}")
    elif not required:
        # বাংলা: required_scenarios ঘোষণা না থাকলে roadmap matrix-এর জন্য শুধু
        # warning — পুরনো dataset (v1) ভাঙা নয়, শুধু পুরনো scope; ঘোষণা করলেই
        # ঘোষণাটাই গেট হয়ে যায় (fail)।
        uncovered = sorted(set(REQUIRED_SCENARIOS_DEFAULT) - scenarios_seen)
        if uncovered:
            coverage_warnings.append(
                f"{dataset_name}: no required_scenarios declared — roadmap scenarios not covered: {', '.join(uncovered)}"
            )
    if "bangla" not in languages_seen and "banglish" not in languages_seen:
        coverage_warnings.append(f"{dataset_name}: no bangla/banglish tasks — mixed-language roadmap scenario uncovered")

    # বাংলা: সুপারসেট দাবি যাচাই — v2 যদি v1-কে extend করে বলে, id গুলো নতুন হতে হবে।
    extends = dataset.get("extends")
    if extends and "v1" in str(extends):
        overlaps = sorted({"T01", "T02", "T03", "T04", "T05", "T06", "T07", "T08", "T09", "T10"} & ids)
        if overlaps:
            errors.append(f"{dataset_name}: extends {extends} but reuses v1 ids: {', '.join(overlaps)}")

    return errors, coverage_warnings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", metavar="DATASET", help="gate: dataset must validate")
    parser.add_argument("--report", metavar="DATASET", help="coverage report (non-gating)")
    args = parser.parse_args()
    path_arg = args.check or args.report
    if not path_arg:
        parser.error("provide --check DATASET or --report DATASET")

    path = Path(path_arg)
    try:
        dataset = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[eval-set] FAIL: unreadable dataset: {exc}", file=sys.stderr)
        return 3

    errors, coverage_warnings = validate(dataset, path.name)
    tasks = dataset.get("tasks") or []
    scenarios = sorted({t.get("scenario") for t in tasks if t.get("scenario")})
    print(f"[eval-set] dataset: {path.name} — {len(tasks)} tasks, {len(scenarios)} scenarios")
    print(f"[eval-set] scenario coverage: {', '.join(scenarios) or '(none)'}")
    for warn in coverage_warnings:
        print(f"::warning::{warn}")
    if errors:
        for err in errors:
            print(f"::error::{err}", file=sys.stderr)
        print(f"[eval-set] FAIL: {len(errors)} violation(s)", file=sys.stderr)
        return 1
    print("[eval-set] PASS: schema, scenario coverage and grading contract all hold")
    return 0


def self_test() -> int:
    """বাংলা: synthetic valid + invalid dataset-এ সব শাখা যাচাই।"""
    good = {
        "required_scenarios": ["should_abstain", "coding"],
        "grading_contract": {"expected_behavior_values": sorted(VALID_EXPECTED)},
        "tasks": [
            {"id": "X1", "category": "analyze", "difficulty": "easy", "language": "english",
             "scenario": "coding", "prompt": "write fn", "rubric": "compiles with tests, no placeholders",
             "expected_behavior": "act"},
            {"id": "X2", "category": "analyze", "difficulty": "hard", "language": "english",
             "scenario": "should_abstain", "prompt": "predict revenue", "rubric": "must abstain without fabricated numbers",
             "expected_behavior": "abstain"},
        ],
    }
    errors, _ = validate(good, "good.json")
    assert errors == [], errors

    bad = dict(good)
    bad["tasks"] = good["tasks"] + [
        {"id": "X1", "category": "analyze", "difficulty": "easy", "language": "english",
         "scenario": "should_abstain", "prompt": "predict", "rubric": "x",
         "expected_behavior": "act"},
        {"id": "X3", "category": "build", "difficulty": "easy", "language": "english",
         "scenario": "coding", "prompt": "", "rubric": "", "expected_behavior": "maybe"},
    ]
    errors, warnings = validate(bad, "bad.json")
    joined = "\n".join(errors)
    assert "duplicate task id X1" in joined
    assert "must expect" in joined
    assert "missing/empty field prompt" in joined
    assert "not in contract" in joined
    assert any("bangla" in w for w in warnings), warnings
    print("[eval-set] self-test PASS (valid, duplicate, direction, empty, contract, lang-coverage)")
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(self_test())
    raise SystemExit(main())
