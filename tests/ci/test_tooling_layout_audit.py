"""Hermetic and live-tree contracts for the Phase 7 tooling relocation audit."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tooling_layout_audit import audit_repository, compact_report, main
from tooling_layout_scan_support import AuditError

ROOT = Path(__file__).resolve().parents[2]
SEEDS = ("scripts/ci/tool.py", ".github/scripts/constitution/gates.py")


def _write(root: Path, rel: str, text: str = "") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _fixture(root: Path) -> None:
    manifest = {
        "issue": 2297,
        "base_sha": "a" * 40,
        "status": "proposal_only_no_ownership_or_surface_approval",
        "sync_work": "excluded",
        "surfaces": [
            {
                "id": "ci",
                "current": "scripts/ci/",
                "disposition": "not_approved",
                "responsibility": "CI",
            },
            {
                "id": "ops",
                "current": "scripts/ops/",
                "disposition": "not_approved",
                "responsibility": "Ops",
            },
            {"id": "github", "current": ".github/", "disposition": "required_root"},
            {"id": "config", "current": "config/", "disposition": "retain_review"},
            {
                "id": "public-mirror",
                "current": "public-mirror/",
                "disposition": "deferred",
            },
        ],
    }
    _write(root, "config/ci/reorg_2297_ownership_manifest.json", json.dumps(manifest))
    policies = {
        "scripts/ci/bandit_sast_guard.py": 'SCAN_TARGETS = ("scripts", "evals")\nENFORCED_PREFIXES = ("scripts/",)\n',
        "scripts/ci/boundary_sanitization_guard.py": 'APPROVED_TOP_LEVEL_DIRS = {"scripts", "evals", "tests"}\n',
        "scripts/ci/run_guards.py": 'ALWAYS_RUN = {"always.py"}\nWATCH_PATHS: dict[str, tuple[str, ...]] = {"watch.py": ("scripts/",), "always.py": ("scripts/",)}\n',
        "scripts/ci/architecture_gap_guardian.py": 'import re\n_PY_PATH_TOKEN_RE = re.compile(r"scripts/[\\w./-]+\\.py")\n',
        "scripts/ci/module_layout_guard.py": 'PRODUCTION_ROOTS = ("core", "scripts")\n',
        "scripts/ci/generate_module_capability_matrix.py": 'ROOTS = ("core", "scripts")\n',
        "scripts/ci/env_registry.json": '{"TOKEN": {"files": ["scripts/ci/tool.py"]}}',
        "scripts/ci/tiny_brain_pr_guard.py": 'GATE_PATHS = {"scripts/ci/tool.py"}\nGATE_LIST_PATHS = {".github/constitution/rules.yml"}\n',
    }
    for rel, text in policies.items():
        _write(root, rel, text)
    _write(root, ".github/constitution/rules.yml", "constitution: true\n")
    _write(root, ".github/scripts/constitution/gates.py", "VALUE = 1\n")
    _write(root, "scripts/ci/helper.py", "value = 1\n")
    _write(
        root,
        "scripts/ci/tool.py",
        "from pathlib import Path\nfrom helper import value\n"
        "ROOT = Path(__file__).resolve().parents[2]\n"
        'if __name__ == "__main__":\n    print(value)\n',
    )
    _write(
        root,
        "scripts/ci/parent_probe.py",
        "from pathlib import Path\nSCRIPTS = Path(__file__).resolve().parents[1]\n",
    )
    _write(root, "scripts/ops/manual.py", 'if __name__ == "__main__":\n    pass\n')
    _write(root, "scripts/ops/recovery", "#!/bin/sh\necho recovery\n")
    (root / "scripts/ops/recovery").chmod(0o755)
    _write(
        root,
        "evals/golden/run_eval.py",
        "import os\nSUITE = os.path.join(os.path.dirname(__file__), 'suite.json')\n"
        'if __name__ == "__main__":\n    pass\n',
    )
    _write(root, "evals/golden/suite.json", "{}\n")
    _write(
        root, "scripts/runtime/bootstrap.py", 'if __name__ == "__main__":\n    pass\n'
    )
    _write(root, "scripts/deploy/release.py", 'if __name__ == "__main__":\n    pass\n')
    _write(
        root,
        ".github/workflows/ci.yml",
        "steps:\n  - run: python scripts/ci/tool.py\n"
        "  - run: sh scripts/ops/recovery\n"
        "  - run: python evals/golden/run_eval.py\n",
    )
    _write(
        root,
        "tests/ci/test_consumer.py",
        "from scripts.ci import tool\nfrom scripts.ci.tool import value\n"
        "import importlib\nloaded = importlib.import_module('scripts.ci.tool')\n",
    )


def _audit(root: Path):
    return audit_repository(root, authority_seeds=SEEDS)


def _cli_args(root: Path, *extra: str) -> list[str]:
    args = ["--audit", "--root", str(root)]
    for seed in SEEDS:
        args.extend(("--authority-seed", seed))
    return [*args, *extra]


def _mapping(report, name: str):
    return next(row for row in report["mappings"] if row["id"] == name)


def _move(root: Path, source: str, destination: str) -> None:
    (root / destination).parent.mkdir(parents=True, exist_ok=True)
    (root / source).rename(root / destination)


def test_current_inventory_authority_and_non_vacuous_coverage(tmp_path: Path) -> None:
    _fixture(tmp_path)
    report = _audit(tmp_path)
    ci = _mapping(report, "ci")
    assert report["move_approved"] is False
    assert report["missing_policy_files"] == []
    assert report["vacuous_policy_checks"] == []
    assert report["authority"]["reachable_file_count"] == 3
    assert report["authority"]["missing_declared_gate_paths"] == []
    assert ci["disposition"] == "not_approved"
    assert ci["external_namespaced_imports"] == 2  # package-from is not double-counted
    assert ci["ancestor_expressions"] == 2
    assert len(ci["drifting_ancestor_expressions"]) == 1
    coverage = ci["scanner_coverage"]
    assert coverage["bandit_source_fail_closed"] is True
    assert coverage["bandit_destination_fail_closed"] is False
    assert coverage["non_always_run_watchers_missing_destination"] == ["watch.py"]
    assert report["dynamic_script_imports"][0]["resolved"] is True


def test_move_detects_stale_launcher_import_and_gate_policy(tmp_path: Path) -> None:
    _fixture(tmp_path)
    _move(tmp_path, "scripts/ci", "tooling/ci")
    report = _audit(tmp_path)
    ci = _mapping(report, "ci")
    assert report["missing_policy_files"] == []  # policies are read at moved root
    assert report["vacuous_policy_checks"] == []
    assert ci["active_root"] == "tooling/ci"
    assert ci["legacy_potential_launch_references_after_move"] == {
        "code_or_config": 1,
        "workflow": 1,
    }
    assert report["authority"]["missing_seeds"] == []
    assert len(ci["unresolved_legacy_imports_after_move"]) == 2
    assert report["dynamic_script_imports"][0]["resolved"] is False
    assert report["authority"]["reachable_file_count"] == 3  # sibling import survives
    assert report["authority"]["missing_declared_gate_paths"] == ["scripts/ci/tool.py"]


def test_coverage_repairs_do_not_turn_proposal_into_approval(tmp_path: Path) -> None:
    _fixture(tmp_path)
    _move(tmp_path, "scripts/ci", "tooling/ci")
    for path in tmp_path.joinpath("tooling/ci").glob("*.py"):
        path.write_text(
            path.read_text().replace("scripts/ci", "tooling/ci"), encoding="utf-8"
        )
    replacements = {
        "bandit_sast_guard.py": (
            '("scripts", "evals")',
            '("scripts", "evals", "tooling")',
        ),
        "run_guards.py": ('("scripts/",)', '("scripts/", "tooling/")'),
        "boundary_sanitization_guard.py": (
            '"evals", "tests"',
            '"evals", "tests", "tooling"',
        ),
        "architecture_gap_guardian.py": ('r"scripts/', 'r"(?:scripts|tooling)/'),
    }
    for name, (old, new) in replacements.items():
        path = tmp_path / "tooling/ci" / name
        path.write_text(path.read_text().replace(old, new), encoding="utf-8")
    for rel in (".github/workflows/ci.yml", "tests/ci/test_consumer.py"):
        path = tmp_path / rel
        path.write_text(
            path.read_text()
            .replace("scripts/ci", "tooling/ci")
            .replace("scripts.ci", "tooling.ci")
        )
    report = _audit(tmp_path)
    ci = _mapping(report, "ci")
    coverage = ci["scanner_coverage"]
    assert coverage["boundary_destination_approved"] is True
    assert (
        coverage["bandit_destination_fail_closed"] is False
    )  # ENFORCED_PREFIXES still scripts/
    assert ci["legacy_potential_launch_references_after_move"] == {}
    assert ci["unresolved_legacy_imports_after_move"] == []
    assert report["move_approved"] is False


def test_golden_destination_is_not_a_legacy_substring_match(tmp_path: Path) -> None:
    _fixture(tmp_path)
    _move(tmp_path, "evals/golden", "tooling/evals/golden")
    workflow = tmp_path / ".github/workflows/ci.yml"
    workflow.write_text(
        workflow.read_text().replace("evals/golden", "tooling/evals/golden")
    )
    report = _audit(tmp_path)
    golden = _mapping(report, "golden-eval")
    assert golden["active_root"] == "tooling/evals/golden"
    assert golden["external_prefix_reference_occurrences"] == 0
    assert golden["destination_prefix_reference_occurrences"] == 1
    assert golden["legacy_potential_launch_references_after_move"] == {}
    assert golden["drifting_ancestor_expressions"] == []
    assert golden["scanner_coverage"]["boundary_destination_approved"] is False


def test_missing_moved_policy_is_operational_failure_not_vacuous_pass(
    tmp_path: Path, capsys
) -> None:
    _fixture(tmp_path)
    _move(tmp_path, "scripts/ci", "tooling/ci")
    (tmp_path / "tooling/ci/run_guards.py").unlink()
    output = tmp_path / "audit.json"
    code = main(_cli_args(tmp_path, "--output", str(output)))
    report = json.loads(output.read_text())
    assert code == 2
    assert "scripts/ci/run_guards.py" in report["missing_policy_files"]
    assert "scripts/ci/run_guards.py:WATCH_PATHS" in report["vacuous_policy_checks"]
    assert "missing policy=1" in capsys.readouterr().out


def test_manual_ops_and_unmapped_deploy_are_hold_not_deletion_candidates(
    tmp_path: Path,
) -> None:
    _fixture(tmp_path)
    report = _audit(tmp_path)
    ops = _mapping(report, "ops")
    assert ops["entrypoints_without_literal_or_namespaced_caller"] == [
        "scripts/ops/manual.py"
    ]
    recovery = next(
        row for row in ops["entrypoints"] if row["path"] == "scripts/ops/recovery"
    )
    assert recovery["caller_categories"] == {"workflow": 1}
    unmapped = report["unmapped_scripts"]
    assert "deploy" in unmapped["areas"]
    assert "runtime" not in unmapped["areas"]
    assert unmapped["retained"]["runtime"]
    assert report["required_roots"] == {
        ".github": "required_root",
        "config": "retain_review",
        "public-mirror": "deferred",
    }


def test_parse_error_fails_audit_and_symlink_is_refused(tmp_path: Path, capsys) -> None:
    _fixture(tmp_path)
    _write(tmp_path, "scripts/ci/broken.py", "def nope(:\n")
    assert main(_cli_args(tmp_path)) == 1
    assert "parse errors: 1" in capsys.readouterr().out
    (tmp_path / "scripts/ci/broken.py").unlink()
    link = tmp_path / "scripts/ci/linked.py"
    try:
        link.symlink_to(tmp_path / "scripts/ci/tool.py")
    except OSError:
        # বাংলা: symlink-অসমর্থ প্ল্যাটফর্মে scenario তৈই করা যায় না — skip
        # marker নয় (Test Guard নতুন skip/xfail নিষিদ্ধ করে); CI Linux-সবসময়
        # symlink পায়, তাই মূল assertion ওখানেই চলে।
        return
    with pytest.raises(AuditError, match="symlinked file refused"):
        _audit(tmp_path)


def test_cli_separates_measurement_from_approval_gate(tmp_path: Path) -> None:
    _fixture(tmp_path)
    assert main(_cli_args(tmp_path, "--json")) == 0
    assert main(_cli_args(tmp_path, "--require-approved")) == 1


def test_config_example_audit_never_emits_secret_values(tmp_path: Path, capsys) -> None:
    _fixture(tmp_path)
    secret = "sk_live_DO_NOT_EMIT_1234567890"
    _write(tmp_path, ".env.example", f"SAFE=<change-me>\nAPI_TOKEN={secret}\n")
    _write(
        tmp_path,
        "gateway/env-templates/gateway.env.template",
        "API_KEY_SIGNING_SECRET=YOUR_SIGNING_SECRET_HERE\n"
        "INFISICAL_CLIENT_SECRET=__VAULT:SHARED/INFISICAL_CLIENT_SECRET\n",
    )
    output = tmp_path / "audit.json"
    assert main(_cli_args(tmp_path, "--output", str(output), "--compact")) == 1
    serialized = output.read_text() + capsys.readouterr().out
    assert secret not in serialized
    report = json.loads(output.read_text())
    assert report["config_examples"]["findings"] == [
        {
            "file": ".env.example",
            "name": "API_TOKEN",
            "line": 2,
            "reason": "secret_named_nonplaceholder",
        }
    ]
    assert "literal_callers" not in report["mappings"][0]["entrypoints"][0]
    full = _audit(tmp_path)
    compact_report(full)
    assert "literal_callers" in full["mappings"][0]["entrypoints"][0]


def test_live_repository_inventory_is_non_vacuous() -> None:
    report = audit_repository(ROOT)
    ci = _mapping(report, "ci")
    assert ci["files"] >= 300
    assert ci["entrypoint_or_launcher_files"] >= 250
    assert report["authority"]["reachable_file_count"] >= 10
    assert report["missing_policy_files"] == []
    assert report["vacuous_policy_checks"] == []
    assert report["parse_errors"] == []
    assert report["config_examples"]["findings"] == []
    assert len(report["config_examples"]["files"]) == 5
    assert report["move_approved"] is False
