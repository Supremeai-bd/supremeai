"""Contract: the cheap, most-often-failing checks run in the unified pipeline's first wave.

বাংলা (PR run-data 2026-12-10): ১০০ PR রানে Tier-1 ব্যর্থতার ২২টি governance roster-এ — replay-তে ২১টিই
new-code budget বা `run_guards.EARLY_CHECKS`-এ ধরা পড়ে। এগুলো `fatal-gate`-এ (প্রথম ঢেউ) চলে, governance
roster বাদ দেয়। এই টেস্ট নিশ্চিত করে: (১) দুই ভাগ মিলে ঠিক আগের roster — কিছু হারায় না, কিছু দুবার নয়;
(২) বাদ দেওয়া নিরাপদ — governance কেবল একই রানে fatal-gate সফল হলেই চলে; (৩) fatal-gate-এর ছোট
install-এই (ruff + PyYAML) early check চলে; (৪) merge-base-এর জন্য পূর্ণ history আছে।
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops" / "ci"))
import run_all_guards  # noqa: E402
import run_guards  # noqa: E402

JOBS = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))["jobs"]
STATUS_FUNCS = ("success()", "failure()", "always()", "cancelled()")


def _lane(*extra: str) -> list[str]:
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert run_all_guards.main(["--fast", "--no-path-filter", "--list", *extra]) == 0
    return out.getvalue().splitlines()


def _runs(job_id: str) -> str:
    return "\n".join(str(s.get("run", "")) for s in JOBS[job_id]["steps"])


def test_early_and_rest_partition_the_fast_lane_exactly():
    full, early, rest = _lane(), _lane("--early", "only"), _lane("--early", "skip")
    assert sorted(early + rest) == sorted(full) and not set(early) & set(rest)
    assert {line.removeprefix("python ") for line in early} == set(run_guards.EARLY_CHECKS)


def test_path_filter_applies_to_both_halves_identically():
    changed = ["ops/ci/run_guards.py", "apps/core/main.py"]  # #2631: core/main.py → apps/core/main.py
    selected, _ = run_guards.select("fast", changed)
    early, rest = run_guards.split_early(selected, "only"), run_guards.split_early(selected, "skip")
    assert sorted(map(tuple, early + rest)) == sorted(map(tuple, selected))
    assert run_guards.split_early(selected, None) == selected


def test_fatal_gate_runs_the_early_checks_and_governance_skips_them():
    # Bangla (queue retired): new_code_budget_guard moved to ci-pr.yml checks (per-PR
    # base ref); the unified fatal-gate keeps only the main-lane early guards.
    assert "run_all_guards.py --fast --early only" in _runs("fatal-gate")
    assert "new_code_budget_guard.py --check" not in _runs("fatal-gate")
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    checks_run = "\n".join(s.get("run", "") for s in ci_pr["checks"]["steps"])
    assert "new_code_budget_guard.py --check" in checks_run
    assert "run_all_guards.py --fast --early skip" in checks_run
    assert "--early skip" not in _runs("fatal-gate")


def test_skipping_in_governance_is_sound():
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    gov = ci_pr["checks"]
    assert "fast-preflight" in gov["needs"]
    cond = str(gov.get("if", ""))
    assert "!cancelled()" in cond and "needs.rank-gate.outputs.is_rank_1 == 'true'" in cond, cond
    assert "if" not in next(s for s in JOBS["fatal-gate"]["steps"] if "--early only" in str(s.get("run", "")))


def test_fatal_gate_has_full_history_for_merge_base_and_path_filter():
    checkout = JOBS["fatal-gate"]["steps"][0]
    assert checkout["uses"].startswith("actions/checkout@") and checkout["with"]["fetch-depth"] == 0


@pytest.mark.parametrize("check", sorted(run_guards.EARLY_CHECKS))
def test_early_checks_need_only_stdlib_and_pyyaml(check):
    # বাংলা: fatal-gate শুধু ruff + PyYAML install করে — early check-এ ভারী dep ঢুকলে প্রথম ঢেউ ভাঙবে।
    script = ROOT / check.split()[0]
    allowed = set(sys.stdlib_module_names) | {"yaml", "scripts", "__future__"}
    local = {p.stem for p in script.parent.glob("*.py")} | {p.name for p in script.parent.iterdir() if p.is_dir()}
    for node in ast.walk(ast.parse(script.read_text(encoding="utf-8"))):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
            [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else [])
        for name in names:
            top = name.split(".")[0]
            assert top in allowed or top in local, f"{check}: imports {name}"
