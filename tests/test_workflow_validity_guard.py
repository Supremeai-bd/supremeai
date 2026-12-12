"""Tests for the workflow structural validity guard.

The guard exists because GitHub enforces structural rules on workflow files that
PyYAML does not. On 2026-11-20 a 26th `workflow_dispatch` input (GitHub's limit
is 25) caused GitHub to reject the whole of `ops-maintenance.yml`; the run showed
zero jobs, so nothing pointed at the cause. These tests pin that rule and the
other structural checks.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ci"))

from workflow_validity_guard import MAX_DISPATCH_INPUTS, validate, validate_composite  # noqa: E402

MINIMAL = "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: e\n"


def _dispatch_inputs(count: int) -> str:
    inputs = "".join(f"      i{n}:\n        type: boolean\n" for n in range(count))
    return (
        "on:\n  workflow_dispatch:\n    inputs:\n"
        + inputs
        + "jobs:\n  a:\n    runs-on: x\n    steps:\n      - run: e\n"
    )


class TestDispatchInputLimit:
    """Rule 9: GitHub rejects the whole file above 25 dispatch inputs."""

    def test_limit_is_25(self):
        assert MAX_DISPATCH_INPUTS == 25

    def test_at_the_limit_is_accepted(self):
        assert validate("<at>", _dispatch_inputs(25)) == []

    def test_one_over_the_limit_is_rejected(self):
        problems = validate("<over>", _dispatch_inputs(26))
        assert len(problems) == 1
        assert "26 workflow_dispatch inputs" in problems[0]
        assert "limit 25" in problems[0]

    def test_far_over_the_limit_is_rejected(self):
        assert validate("<way-over>", _dispatch_inputs(40))

    def test_no_dispatch_trigger_is_fine(self):
        assert validate("<inline>", MINIMAL) == []


class TestStructuralRules:
    def test_minimal_workflow_is_clean(self):
        assert validate("<min>", MINIMAL) == []

    def test_missing_on_is_reported(self):
        text = "jobs:\n  a:\n    runs-on: x\n    steps:\n      - run: e\n"
        assert any("no `on:` trigger" in p for p in validate("<p>", text))

    def test_scalar_on_is_accepted(self):
        # `on: push` parses to {True: "push"}; presence must not be truthiness.
        assert validate("<scalar>", MINIMAL) == []

    def test_dangling_needs_is_reported(self):
        text = (
            "on: push\njobs:\n  a:\n    needs: ghost\n"
            "    runs-on: x\n    steps:\n      - run: e\n"
        )
        assert any("unknown job 'ghost'" in p for p in validate("<p>", text))

    def test_missing_runs_on_is_reported(self):
        text = "on: push\njobs:\n  a:\n    steps:\n      - run: e\n"
        assert any("no `runs-on`" in p for p in validate("<p>", text))

    def test_step_with_neither_uses_nor_run(self):
        text = "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - name: s\n"
        assert any("neither `uses` nor `run`" in p for p in validate("<p>", text))

    def test_step_with_both_uses_and_run(self):
        text = (
            "on: push\njobs:\n  a:\n    runs-on: x\n"
            "    steps:\n      - uses: a/b@v1\n        run: e\n"
        )
        assert any("both `uses` and `run`" in p for p in validate("<p>", text))

    def test_reusable_workflow_job_is_accepted(self):
        text = "on: push\njobs:\n  a:\n    uses: o/r/.github/workflows/w.yml@v1\n"
        assert validate("<reuse>", text) == []

    def test_invalid_permission_scope_is_reported(self):
        text = (
            "on: push\npermissions:\n  bogus: read\njobs:\n"
            "  a:\n    runs-on: x\n    steps:\n      - run: e\n"
        )
        assert any("unknown permission scope" in p for p in validate("<p>", text))

    def test_invalid_permission_level_is_reported(self):
        text = (
            "on: push\npermissions:\n  contents: admin\njobs:\n"
            "  a:\n    runs-on: x\n    steps:\n      - run: e\n"
        )
        assert any("invalid level" in p for p in validate("<p>", text))

    def test_unparseable_yaml_is_reported(self):
        problems = validate("<bad>", "on: [unclosed\n")
        assert len(problems) == 1
        assert "YAML does not parse" in problems[0]

    def test_non_mapping_document_is_reported(self):
        assert any("not a mapping" in p for p in validate("<list>", "- a\n- b\n"))


class TestRealRepository:
    """The guard must pass on every workflow actually committed in this repo."""

    def test_all_committed_workflows_are_structurally_valid(self):
        root = Path(__file__).resolve().parents[1]
        workflows = sorted((root / ".github" / "workflows").glob("*.y*ml"))
        assert workflows, "no workflow files found"
        problems = []
        for path in workflows:
            problems.extend(validate(str(path), path.read_text(encoding="utf-8")))
        assert problems == []

    def test_dispatch_input_limit_is_respected_by_every_workflow(self):
        """The exact regression: no workflow may exceed GitHub's 25-input cap."""
        import yaml

        root = Path(__file__).resolve().parents[1]
        for path in sorted((root / ".github" / "workflows").glob("*.y*ml")):
            doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            triggers = doc.get("on", doc.get(True))
            if not isinstance(triggers, dict):
                continue
            dispatch = triggers.get("workflow_dispatch")
            if not isinstance(dispatch, dict):
                continue
            inputs = dispatch.get("inputs") or {}
            assert len(inputs) <= MAX_DISPATCH_INPUTS, (
                f"{path.name} defines {len(inputs)} workflow_dispatch inputs; "
                f"GitHub rejects the entire file above {MAX_DISPATCH_INPUTS}"
            )


def test_composite_run_steps_require_shell():
    from workflow_validity_guard import validate_composite
    broken = 'runs:\n  using: composite\n  steps:\n    - name: probe\n      run: echo hi\n'
    assert any('missing required `shell`' in p for p in validate_composite('<broken>', broken))
    fixed = broken.replace('      run:', '      shell: bash\n      run:')
    assert validate_composite('<fixed>', fixed) == []
    assert validate_composite('<node>', 'runs:\n  using: node24\n  main: index.js\n') == []


def test_all_repository_composite_actions_are_valid():
    from workflow_validity_guard import validate_composite
    root = Path(__file__).resolve().parents[1]
    actions = list((root / '.github/actions').glob('*/action.y*ml'))
    assert actions
    assert not [problem for path in actions for problem in validate_composite(str(path), path.read_text())]


class TestRepoScriptResolves:
    """Rule 11 (#2152 regression): sub-path-only checkout ⇒ `scripts/...` needs a working-directory."""

    @staticmethod
    def _job(step_extra: str = "", run: str = "python3 scripts/ci/apply_label.py remove") -> str:
        return (
            "on: push\njobs:\n  merge:\n    runs-on: x\n    steps:\n"
            "      - uses: actions/checkout@v5\n        with:\n          path: _verifier-base\n"
            f"      - name: release\n        run: {run}\n{step_extra}"
        )

    def test_missing_working_directory_is_rejected(self):
        problems = validate("<w>", self._job())
        assert len(problems) == 1 and "scripts/ci/apply_label.py" in problems[0]

    def test_working_directory_or_cd_is_accepted(self):
        assert validate("<w>", self._job("        working-directory: _verifier-base\n")) == []
        assert validate("<w>", self._job(run="cd _verifier-base && python3 scripts/ci/x.py")) == []

    def test_root_checkout_and_non_script_runs_are_accepted(self):
        root = "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - uses: actions/checkout@v5\n      - run: python3 scripts/ci/x.py\n"
        assert validate("<w>", root) == []
        assert validate("<w>", self._job(run="echo scripts/ci/x.py")) == []


class TestDuplicateKeys:
    """Rule 8 (#2192 regression): duplicate mapping keys make GitHub reject the whole file."""

    BASE = "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: e\n"

    def test_duplicate_step_key_is_rejected_with_line(self):
        problems = validate("<w>", self.BASE + "        working-directory: b\n        working-directory: b\n")
        assert len(problems) == 1 and "duplicate key 'working-directory'" in problems[0]
        assert "line 7" in problems[0]

    def test_duplicate_env_key_and_job_id_are_rejected(self):
        env = self.BASE + "        env:\n          A: 1\n          A: 2\n"
        assert "duplicate key 'A'" in validate("<w>", env)[0]
        assert "duplicate key 'a'" in validate("<w>", self.BASE + "  a:\n    runs-on: y\n    steps:\n      - run: e\n")[0]

    def test_same_key_in_sibling_mappings_and_composite_actions(self):
        siblings = self.BASE + "        env:\n          A: 1\n      - run: f\n        env:\n          A: 1\n"
        assert validate("<w>", siblings) == []
        action = ("runs:\n  using: composite\n  steps:\n    - run: e\n      shell: bash\n"
                  "      shell: bash\n")
        assert "duplicate key 'shell'" in validate_composite("<a>", action)[0]


class TestReusablePermissions:
    """Rule 12 (#2193 first push): callee asking `checks: read` the caller never granted → startup_failure."""

    CALLER = ("on: push\njobs:\n  ops:\n    uses: ./.github/workflows/_ops.yml\n"
              "    permissions:\n      contents: write\n      pull-requests: write\n")

    @staticmethod
    def _callee(perms: str) -> str:
        return f"on: workflow_call\njobs:\n  a:\n    runs-on: x\n    permissions:\n{perms}    steps:\n      - run: e\n"

    def _check(self, callee_perms: str, caller: str | None = None) -> list[str]:
        from workflow_validity_guard import check_reusable_permissions
        return check_reusable_permissions({".github/workflows/ci.yml": caller or self.CALLER,
                                           ".github/workflows/_ops.yml": self._callee(callee_perms)})

    def test_scope_beyond_caller_grant_is_rejected(self):
        problems = self._check("      contents: read\n      checks: read\n")
        assert len(problems) == 1 and "checks: read" in problems[0] and "startup_failure" in problems[0]

    def test_write_beyond_read_grant_is_rejected_and_subset_is_accepted(self):
        caller = self.CALLER.replace("contents: write", "contents: read")
        assert self._check("      contents: write\n", caller)
        assert self._check("      contents: read\n      pull-requests: write\n") == []

    def test_callers_without_explicit_grant_are_not_judged(self):
        caller = "on: push\njobs:\n  ops:\n    uses: ./.github/workflows/_ops.yml\n"
        assert self._check("      checks: write\n", caller) == []
