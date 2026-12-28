"""Failure triage (autofix router, Tier-1) — offline পরীক্ষা।

লক করা গুণ: security/process সবসময় human; infra signature infra; generated-only
script-fixable; tests/ci stale-test; app/source test failure llm-fixable;
কিছু না পেলে human (unmapped) + md output খালি (noise নয়)।
"""

from __future__ import annotations

import json

from ops.ci.failure_triage import (
    classify,
    load_priority_file,
    main as triage_main,
    render_markdown,
)


def test_security_jobs_are_human_never_autofix():
    r = classify(["PR CodeQL (python)"], ["apps/core/tests/test_x.py"])
    assert r["label"] == "human" and not r["auto_fix_allowed"]
    assert "#1809" in r["reason"]


def test_process_jobs_are_human():
    r = classify(["PR Branch Freshness (live main sync)"], [])
    assert r["label"] == "human"
    assert "freshness" in r["reason"]


def test_infra_signature_is_infra():
    r = classify(
        ["PR Tests (Tier 2 battery) (battery-1)"],
        ["apps/core/tests/test_x.py"],
        "urllib3.exceptions.ConnectTimeoutError: connection timed out after 30s",
    )
    assert r["label"] == "infra"


def test_generated_only_files_are_script_fixable():
    r = classify(
        ["PR Checks (Tier 1: syntax + guards + fast suite + readiness)"],
        ["ops/ops/_INDEX.md", "docs/generated/LABEL_POLICY.md"],
    )
    assert r["label"] == "script-fixable" and r["auto_fix_allowed"] is True


def test_tests_ci_failure_is_stale_test():
    r = classify(
        ["PR Checks (Tier 1: syntax + guards + fast suite + readiness)"],
        ["tests/ci/test_pr_pipeline_efficiency.py"],
    )
    assert r["label"] == "stale-test" and not r["auto_fix_allowed"]


def test_app_test_failure_is_llm_fixable():
    r = classify(
        ["PR Tests (Tier 2 battery) (battery-2)"],
        ["apps/core/tests/agents/test_agents_unified.py"],
    )
    assert r["label"] == "llm-fixable" and not r["auto_fix_allowed"]


def test_no_inputs_is_human_unmapped():
    r = classify([], [])
    assert r["label"] == "human"
    assert render_markdown(r) == ""  # আগের failure নেই — summary noise নয়


def test_load_priority_file_formats(tmp_path):
    dict_file = tmp_path / "jobs.json"
    dict_file.write_text(
        json.dumps({"jobs": ["J1"], "files": ["tests/ci/test_a.py"]}), encoding="utf-8"
    )
    assert load_priority_file(str(dict_file)) == (["J1"], ["tests/ci/test_a.py"])

    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps(["J1", "J2"]), encoding="utf-8")
    assert load_priority_file(str(legacy)) == (["J1", "J2"], [])

    assert load_priority_file(str(tmp_path / "missing.json")) == ([], [])


def test_main_markdown_and_json_exit_zero(tmp_path, capsys):
    jobs_file = tmp_path / "jobs.json"
    jobs_file.write_text(
        json.dumps({"jobs": ["PR Tests (Tier 2 battery) (guards)"],
                    "files": ["tests/ci/test_a.py"]}),
        encoding="utf-8",
    )
    assert triage_main(["--jobs-file", str(jobs_file), "--format", "md"]) == 0
    out = capsys.readouterr().out
    assert "stale-test" in out and "Failure triage" in out

    assert triage_main(["--jobs-file", str(jobs_file)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["label"] == "stale-test"
    assert payload["files"] == ["tests/ci/test_a.py"]


def test_gate_pass_for_script_fixable():
    r = classify(["PR Checks"], ["ops/ops/_INDEX.md"])
    assert r["gate"]["outcome"] == "pass"
    assert all(r["gate"]["questions"].values())


def test_gate_kill_for_infra_signature():
    r = classify(["PR Tests"], ["apps/core/tests/test_x.py"], "connection timed out")
    assert r["gate"]["outcome"] == "kill"
    assert r["gate"]["questions"]["Q2_in_scope"] is False
    assert r["gate"]["questions"]["Q5_not_known_flake"] is False


def test_gate_chain_for_security_and_stale_test():
    r = classify(["PR CodeQL (python)"], ["apps/core/tests/test_x.py"])
    assert r["gate"]["outcome"] == "chain"
    assert r["gate"]["questions"]["Q7_policy_allows_automation"] is False
    r2 = classify(["PR Checks"], ["tests/ci/test_a.py"])
    assert r2["gate"]["outcome"] == "chain"


def test_gate_chain_for_llm_fixable():
    r = classify(["PR Tests"], ["apps/core/tests/test_x.py"])
    assert r["gate"]["outcome"] == "chain"
    assert r["gate"]["questions"]["Q6_fix_lane_available"] is True


def test_gate_downgrade_for_unmapped_and_kill_for_empty():
    r = classify(["Some Job"], [])
    assert r["gate"]["outcome"] == "downgrade"
    assert r["gate"]["questions"]["Q3_confident_route"] is False
    e = classify([], [])
    assert e["gate"]["outcome"] == "kill"
    assert e["gate"]["questions"]["Q1_evidence_present"] is False


def test_main_json_flag_alias_and_md_gate_line(tmp_path, capsys):
    jobs_file = tmp_path / "jobs.json"
    jobs_file.write_text(
        json.dumps({"jobs": ["PR Checks"], "files": ["ops/ops/_INDEX.md"]}),
        encoding="utf-8",
    )
    assert triage_main(["--jobs-file", str(jobs_file), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["gate"]["outcome"] == "pass"

    assert triage_main(["--jobs-file", str(jobs_file), "--format", "md"]) == 0
    assert "Gate:" in capsys.readouterr().out
