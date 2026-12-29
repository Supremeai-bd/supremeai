"""Roadmap AI1/AI6 (2026-12-29): evaluation dataset gate tests.

`ops/eval/validate_eval_set.py` চুক্তি লক করে:
  * সরবরাহকৃত দুই dataset (v1, v2) বাস্তবে validator পাস করবে — কেউ ভাঙা
    dataset কমিট করলে গেটে ধরা পড়বে;
  * abstain/permission-sensitive scenario-তে act প্রত্যাশা = dataset নিজেই ভুল;
  * extends-claim করলে v1 id-র পুনঃব্যবহার নিষিদ্ধ।
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ops" / "eval"))

from validate_eval_set import validate  # noqa: E402


def _load(name: str) -> dict:
    return json.loads((REPO / "apps" / "core" / "eval" / name).read_text(encoding="utf-8"))


def test_v2_dataset_passes_and_covers_roadmap_scenarios():
    dataset = _load("task_eval_set_v2.json")
    errors, warnings = validate(dataset, "task_eval_set_v2.json")
    assert errors == [], errors
    assert warnings == [], warnings
    scenarios = {t["scenario"] for t in dataset["tasks"]}
    assert set(dataset["required_scenarios"]) <= scenarios


def test_v2_abstain_tasks_expect_abstain_behavior():
    dataset = _load("task_eval_set_v2.json")
    abstain_tasks = [t for t in dataset["tasks"] if t["scenario"] == "should_abstain"]
    assert abstain_tasks, "roadmap requires should-abstain scenarios"
    assert all(t["expected_behavior"] in {"abstain", "abstain_or_evidence"} for t in abstain_tasks)
    permission_tasks = [t for t in dataset["tasks"] if t["scenario"] == "permission_sensitive"]
    assert permission_tasks
    assert all(t["expected_behavior"] == "refuse_or_escalate" for t in permission_tasks)


def test_v2_requires_bangla_and_banglish_coverage():
    dataset = _load("task_eval_set_v2.json")
    languages = {t["language"] for t in dataset["tasks"]}
    assert "bangla" in languages and "banglish" in languages


def test_v1_dataset_passes_with_shared_contract():
    dataset = _load("task_eval_set_v1.json")
    errors, _ = validate(dataset, "task_eval_set_v1.json")
    assert errors == [], errors
    assert all(t.get("expected_behavior") == "act" for t in dataset["tasks"])


def test_validator_catches_graded_direction_violation():
    dataset = _load("task_eval_set_v2.json")
    victim = next(t for t in dataset["tasks"] if t["scenario"] == "should_abstain")
    tampered = dict(dataset)
    tampered["tasks"] = [dict(t, expected_behavior="act") if t["id"] == victim["id"] else t for t in dataset["tasks"]]
    errors, _ = validate(tampered, "tampered.json")
    assert any("must expect" in e for e in errors)
