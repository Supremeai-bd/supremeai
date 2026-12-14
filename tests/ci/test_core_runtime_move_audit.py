"""Hermetic and current-tree checks for the Agent 4 Core runtime move audit."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from core_runtime_move_audit import AuditError, audit_repository, main, render_summary
from core_runtime_scan_support import import_roots, local_spec

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def current_report() -> dict:
    return audit_repository(ROOT)


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_current_checkout_is_scanned_without_vacuous_pass(current_report: dict) -> None:
    assert current_report["files"]["core_production_py"] > 1_000
    assert current_report["files"]["missing_required_runtime_paths"] == []
    assert current_report["parse_errors"] == []
    assert current_report["imports"]["core_bare_imports_production"] > 0
    assert (
        current_report["imports"]["external_namespaced_imports_by_area"]["gateway"] > 0
    )
    assert current_report["path_coupling"]["sys_modules_alias_operations"] > 0
    assert current_report["path_coupling"]["path_extension_bridges"]
    assert current_report["deployment"]["core_family_not_in_render_blueprint"] == [
        "core",
        "worker",
        "brain",
    ]
    assert "NOT approval" in render_summary(current_report)


def test_no_new_unresolved_static_core_import(current_report: dict) -> None:
    # Two pre-existing optional digital-twin imports may shrink to zero, but a
    # relocation must not introduce another unresolved production reference.
    known = {
        (
            "core/self_evolution/digital_twin/remediation_engine.py",
            "core.monitoring.health_checker",
        ),
        (
            "core/self_evolution/digital_twin/remediation_engine.py",
            "core.backup.backup_manager",
        ),
    }
    actual = {
        (item["path"], item["module"])
        for item in current_report["imports"]["unresolved_static_core_imports"]
    }
    assert actual <= known


def test_moved_layout_requires_both_package_parent_and_flat_root(
    tmp_path: Path,
) -> None:
    core = tmp_path / "services" / "core"
    _write(core / "__init__.py")
    _write(core / "config.py", "VALUE = 1\n")
    _write(core / "worker.py", "app = object()\n")
    _write(core / "api" / "__init__.py", "router = object()\n")

    package_parent, flat_root = import_roots(tmp_path, "services/core")
    assert package_parent == tmp_path / "services"
    assert flat_root == core
    assert local_spec("core", [package_parent]) is not None
    assert local_spec("core.config", [package_parent]) is not None
    assert local_spec("core.api", [package_parent]) is not None
    assert local_spec("config", [flat_root]) is not None
    assert local_spec("worker", [flat_root]) is not None

    # Neither legacy root alone satisfies both namespaces.
    assert local_spec("core", [tmp_path]) is None
    assert local_spec("config", [package_parent]) is None
    assert local_spec("worker", [package_parent]) is None


def test_repo_config_directory_cannot_impersonate_core_config(tmp_path: Path) -> None:
    core = tmp_path / "services" / "core"
    _write(core / "__init__.py")
    _write(core / "config.py", "settings = object()\n")
    _write(tmp_path / "config" / "service_registry.yaml", "services: {}\n")
    package_parent, flat_root = import_roots(tmp_path, "services/core")

    wrong = local_spec("config", [tmp_path, package_parent])
    assert wrong is not None and wrong.origin is None  # repo config/ namespace only
    resolved = local_spec("config", [tmp_path, package_parent, flat_root])
    assert resolved is not None and Path(resolved.origin) == core / "config.py"


def test_whole_tree_move_keeps_internal_paths_and_exposes_root_depth_drift(
    tmp_path: Path,
) -> None:
    core = tmp_path / "core"
    _write(core / "__init__.py")
    _write(core / "config.py", "VALUE = 1\n")
    _write(
        core / "api" / "__init__.py",
        "from pathlib import Path\nCORE = Path(__file__).resolve().parents[1]\n",
    )
    _write(core / "services" / "__init__.py")
    _write(
        core / "services" / "billing" / "tiers.py",
        "from pathlib import Path\nCORE = Path(__file__).resolve().parents[2]\n",
    )
    _write(
        core / "security" / "loader.py",
        "from pathlib import Path\n"
        "from config import VALUE\n"
        "from core.api import CORE\n"
        "from services.billing.tiers import CORE as BILLING_CORE\n"
        "ROOT = Path(__file__).resolve().parents[2]\n",
    )

    before = audit_repository(tmp_path)
    services = tmp_path / "services"
    services.mkdir()
    core.rename(services / "core")
    after = audit_repository(tmp_path, "services/core")

    assert before["path_coupling"]["production_core_internal_ancestor_references"] == 2
    assert after["path_coupling"]["production_core_internal_ancestor_references"] == 2
    before_external = before["path_coupling"]["external_ancestor_details"][0]
    after_external = after["path_coupling"]["external_ancestor_details"][0]
    assert before_external["current_target"] == "repo_root"
    assert before_external["resolved_base"] == "."
    assert after_external["resolved_base"] == "services"
    assert after_external["current_target"] == "repo_subdirectory"
    assert after["imports"]["layout_root_collisions"] == ["services"]
    assert after["imports"]["core_bare_imports_production"] == 2
    assert after["imports"]["cross_tree_or_shadowed_bare_imports_production"] == 0
    assert after["imports"]["unresolved_static_core_imports"] == []
    package_parent, flat_root = import_roots(tmp_path, "services/core")
    resolved = local_spec("services.billing.tiers", [package_parent, flat_root])
    assert resolved is not None
    assert Path(resolved.origin) == services / "core/services/billing/tiers.py"


def test_parent_and_dirname_chains_are_counted_once(tmp_path: Path) -> None:
    _write(tmp_path / "core" / "__init__.py")
    _write(
        tmp_path / "core" / "a" / "b" / "module.py",
        "import os\n"
        "from pathlib import Path\n"
        "A = Path(__file__).resolve().parent.parent.parent\n"
        "B = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n"
        "C = Path(__file__).resolve().parents[3]\n",
    )
    coupling = audit_repository(tmp_path)["path_coupling"]
    assert coupling["production_ancestor_references"] == 3
    assert coupling["production_core_internal_ancestor_references"] == 2
    assert coupling["production_external_ancestor_references"] == 1


def test_cross_tree_imports_assets_and_reference_categories(tmp_path: Path) -> None:
    _write(tmp_path / "core" / "__init__.py")
    _write(tmp_path / "core" / "config.py", "settings = object()\n")
    _write(tmp_path / "core" / "scripts" / "__init__.py")
    _write(tmp_path / "core" / "consumer.py", "import scripts.ci.worker\n")
    _write(tmp_path / "core" / "data.json", "{}\n")
    _write(tmp_path / "core" / "tests" / "fixture.sql", "SELECT 1;\n")
    _write(tmp_path / "scripts" / "ci" / "worker.py", "VALUE = 1\n")
    _write(
        tmp_path / "gateway" / "service" / "app.py",
        "from core.config import settings\n",
    )
    _write(tmp_path / "gateway" / "tests" / "test_app.py", "import core.config\n")
    _write(tmp_path / ".github" / "workflows" / "ci.yml", "# core/**\n")
    _write(
        tmp_path / "config" / "ci" / "module_layout_baseline.json",
        '{"p": "core/a.py"}\n',
    )
    _write(tmp_path / "docs" / "architecture" / "note.md", "`core/config.py`\n")

    report = audit_repository(tmp_path)
    imports = report["imports"]
    assert imports["unresolved_static_core_imports"] == []
    assert imports["cross_tree_or_shadowed_bare_imports_production"] == 1
    assert imports["external_namespaced_imports_by_area"] == {"gateway": 1}
    assert imports["external_namespaced_test_imports_by_area"] == {"gateway": 1}
    assert report["assets"]["paths"] == ["core/data.json"]
    categories = report["external_legacy_core_references"]["references_by_category"]
    assert categories == {
        "documentation": 1,
        "generated_or_baseline": 1,
        "workflow": 1,
    }


def test_unresolved_import_is_reported_without_claiming_boot_failure(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "core" / "__init__.py")
    _write(tmp_path / "core" / "optional_consumer.py", "import core.optional_missing\n")
    report = audit_repository(tmp_path)
    assert report["parse_errors"] == []
    assert report["imports"]["unresolved_static_core_imports"] == [
        {
            "path": "core/optional_consumer.py",
            "line": 1,
            "module": "core.optional_missing",
            "mode": "core",
        }
    ]


def test_parse_error_writes_evidence_and_fails_closed(tmp_path: Path, capsys) -> None:
    _write(tmp_path / "core" / "__init__.py")
    _write(tmp_path / "core" / "broken.py", "def nope(:\n")
    output = tmp_path / "report.json"
    exit_code = main(["--audit", "--root", str(tmp_path), "--output", str(output)])
    assert exit_code == 1
    assert json.loads(output.read_text(encoding="utf-8"))["parse_errors"]
    assert "parse errors: 1" in capsys.readouterr().out


def test_missing_or_symlinked_core_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(AuditError):
        audit_repository(tmp_path)
    target = tmp_path / "actual-core"
    target.mkdir()
    link = tmp_path / "core"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks unavailable on this platform")
    with pytest.raises(AuditError, match="symlinked Core"):
        audit_repository(tmp_path)


def test_deployment_audit_separates_blueprint_from_dashboard_evidence(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "core" / "__init__.py")
    _write(
        tmp_path / "config" / "service_registry.yaml",
        "services:\n"
        "  core: {render_name: primary, dockerfile: core/Dockerfile, docker_context: core}\n"
        "  worker: {render_name: worker, dockerfile: core/Dockerfile, docker_context: core}\n"
        "  brain: {render_name: brain, docker_context: core/services/brain}\n"
        "  api: {render_name: api, dockerfile: gateway/Dockerfile, docker_context: .}\n",
    )
    _write(tmp_path / "render.yaml", "services:\n  - {name: api}\n")
    deployment = audit_repository(tmp_path)["deployment"]
    assert deployment["core_family_not_in_render_blueprint"] == [
        "core",
        "worker",
        "brain",
    ]
    assert (
        "dockerfile=core/Dockerfile" in deployment["legacy_core_path_strings"]["core"]
    )

    _write(tmp_path / "render.yaml", "services: [\n")
    with pytest.raises(AuditError, match="cannot parse deployment manifests"):
        audit_repository(tmp_path)
