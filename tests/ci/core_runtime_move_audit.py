"""Offline Core runtime relocation audit for issue #2297 (Agent 4).

This measures a current or isolated candidate checkout; it is not move
authorization and never edits code, ``sys.path`` or generated baselines::

    python tests/ci/core_runtime_move_audit.py --audit
    python tests/ci/core_runtime_move_audit.py --audit --json
    python tests/ci/core_runtime_move_audit.py --audit \
        --root /tmp/supremeai-candidate --core-dir services/core \
        --output /tmp/core-runtime-candidate.json

``core`` remains the Python namespace. The report distinguishes its package
parent (repo root or ``services/``) from the flat Core root needed by legacy
imports such as ``database.session`` and ``worker:app``. Static analysis is not
a Python 3.12 Docker build/boot or Render dashboard verification.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

import yaml
from core_runtime_scan_support import (
    SKIP_DIRS,
    import_roots,
    inside_core,
    is_production_core,
    is_within,
    rel_path,
    scan_python_files,
)

SCHEMA = 1
DEFAULT_ROOT = Path(__file__).resolve().parents[2]
MAX_TEXT_BYTES = 2_000_000
LEGACY_CORE_PATH = re.compile(r"(?<![A-Za-z0-9_./-])core/")
REQUIRED_RUNTIME_PATHS = (
    "__init__.py",
    "main.py",
    "app.py",
    "app_builder.py",
    "worker.py",
    "worker_service.py",
    "Dockerfile",
    "requirements.lock",
    "pyproject.toml",
    "openapi.json",
    "agent_registry.json",
    "ai_routing.json",
    "security/infisical_loader.py",
    "alembic_migrations/env.py",
    "alembic_migrations/script.py.mako",
    "config/service_topology.yaml",
    "services/brain/Dockerfile",
    "services/brain/main.py",
    "services/brain/requirements.txt",
    "services/scraper/main.py",
    "services/scraper/security.py",
    "client/supreme-node/daemon.py",
    "pyerrorfix/__main__.py",
    "competitive_kit/__main__.py",
    "tools/gap_finder/__main__.py",
    "tools/social/telegram_bot/__main__.py",
)
ASSET_EXTENSIONS = frozenset(
    {
        ".cfg",
        ".csv",
        ".html",
        ".ini",
        ".j2",
        ".jinja",
        ".json",
        ".jsonl",
        ".lock",
        ".mako",
        ".plist",
        ".proto",
        ".rules",
        ".service",
        ".sh",
        ".sql",
        ".toml",
        ".txt",
        ".yaml",
        ".yml",
    }
)
DOC_FILES = frozenset(
    {
        "AGENTS.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "ECOSYSTEM_MAP.md",
        "LICENSE",
        "README.md",
        "SECURITY.md",
    }
)
GENERATED_FILES = frozenset(
    {"docs/architecture/MODULE_MAP.md", "scripts/ci/env_registry.json"}
)


class AuditError(RuntimeError):
    """The repository cannot be measured honestly."""


def _iter_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for directory, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if name not in SKIP_DIRS)
        base = Path(directory)
        for name in sorted(filenames):
            path = base / name
            if path.is_file() and not path.is_symlink():
                files.append(path)
    return files


def _reference_category(rel: str) -> str:
    path = PurePosixPath(rel)
    if rel.startswith(".github/workflows/"):
        return "workflow"
    if (
        rel.startswith("docs/generated/")
        or "baseline" in path.name
        or rel in GENERATED_FILES
    ):
        return "generated_or_baseline"
    if rel.startswith("docs/") or path.suffix == ".md" or rel in DOC_FILES:
        return "documentation"
    if (
        rel.startswith("tests/")
        or "tests" in path.parts
        or path.name.startswith("test_")
    ):
        return "test"
    return "runtime_code_config"


def _external_path_references(
    files: Iterable[Path], root: Path, core_dir: str
) -> dict[str, Any]:
    counts: collections.Counter[str] = collections.Counter()
    category_files: dict[str, set[str]] = collections.defaultdict(set)
    file_counts: collections.Counter[str] = collections.Counter()
    samples: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    unreadable: list[str] = []
    oversized: list[str] = []
    for path in files:
        rel = rel_path(path, root)
        if inside_core(rel, core_dir):
            continue
        try:
            if path.stat().st_size > MAX_TEXT_BYTES:
                oversized.append(rel)
                continue
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            unreadable.append(rel)
            continue
        for line_number, line in enumerate(text.splitlines(), 1):
            if not LEGACY_CORE_PATH.search(line):
                continue
            category = _reference_category(rel)
            counts[category] += 1
            category_files[category].add(rel)
            file_counts[f"{category}:{rel}"] += 1
            if (
                category in {"workflow", "runtime_code_config"}
                and len(samples[category]) < 120
            ):
                samples[category].append(
                    {"path": rel, "line": line_number, "text": line.strip()[:220]}
                )
    top: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for key, count in file_counts.most_common():
        category, rel = key.split(":", 1)
        if len(top[category]) < 25:
            top[category].append({"path": rel, "references": count})
    return {
        "references_by_category": dict(sorted(counts.items())),
        "files_by_category": {
            key: len(value) for key, value in sorted(category_files.items())
        },
        "top_files_by_category": dict(sorted(top.items())),
        "samples": dict(sorted(samples.items())),
        "oversized_files_not_scanned": oversized,
        "unreadable_files_not_scanned": unreadable,
    }


def _legacy_strings(value: Any, prefix: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{prefix}.{key}" if prefix else str(key)
            hits.extend(_legacy_strings(item, child))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            hits.extend(_legacy_strings(item, f"{prefix}[{index}]"))
    elif isinstance(value, str) and (value == "core" or LEGACY_CORE_PATH.search(value)):
        hits.append(f"{prefix}={value}")
    return hits


def _deployment_audit(root: Path) -> dict[str, Any]:
    registry_path = root / "config" / "service_registry.yaml"
    render_path = root / "render.yaml"
    if not registry_path.is_file() and not render_path.is_file():
        return {"status": "not_declared_in_fixture"}
    try:
        registry = (
            yaml.safe_load(registry_path.read_text(encoding="utf-8"))
            if registry_path.is_file()
            else {}
        )
        blueprint = (
            yaml.safe_load(render_path.read_text(encoding="utf-8"))
            if render_path.is_file()
            else {}
        )
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        raise AuditError(f"cannot parse deployment manifests: {exc}") from exc
    if not isinstance(registry, dict) or not isinstance(blueprint, dict):
        raise AuditError("deployment manifests must contain top-level mappings")
    services = registry.get("services", {})
    render_services = blueprint.get("services", [])
    if not isinstance(services, dict) or not isinstance(render_services, list):
        raise AuditError("invalid services shape in deployment manifests")
    blueprint_names = {
        item.get("name")
        for item in render_services
        if isinstance(item, dict) and item.get("name")
    }
    safe_keys = (
        "render_name",
        "platform",
        "runtime",
        "dockerfile",
        "docker_context",
        "root_dir",
        "entrypoint",
        "watch_paths",
        "exclude_paths",
    )
    selected: dict[str, Any] = {}
    legacy: dict[str, list[str]] = {}
    dashboard_only: list[str] = []
    for name in ("core", "worker", "brain", "api", "scraper", "mcp"):
        spec = services.get(name)
        if not isinstance(spec, dict):
            continue
        selected[name] = {key: spec[key] for key in safe_keys if key in spec}
        legacy[name] = _legacy_strings(selected[name])
        if (
            name in {"core", "worker", "brain"}
            and spec.get("render_name") not in blueprint_names
        ):
            dashboard_only.append(name)
    return {
        "status": "inspected",
        "blueprint_service_names": sorted(str(name) for name in blueprint_names),
        "core_family_not_in_render_blueprint": dashboard_only,
        "registry": selected,
        "legacy_core_path_strings": legacy,
        "note": (
            "Absence from render.yaml is not proof of absence from Render; "
            "dashboard-managed settings require separate owner evidence."
        ),
    }


def _asset_inventory(
    files: Iterable[Path], root: Path, core_dir: str
) -> dict[str, Any]:
    paths: list[str] = []
    extensions: collections.Counter[str] = collections.Counter()
    for path in files:
        rel = rel_path(path, root)
        extension = path.suffix.lower()
        if is_production_core(rel, core_dir) and extension in ASSET_EXTENSIONS:
            paths.append(rel)
            extensions[extension] += 1
    return {
        "runtime_candidate_count": len(paths),
        "by_extension": dict(sorted(extensions.items())),
        "paths": paths,
    }


def audit_repository(root: Path, core_dir: str = "core") -> dict[str, Any]:
    """Measure a checkout without importing or modifying application code."""
    root = root.resolve()
    declared_core = root / core_dir
    core_path = declared_core.resolve()
    if not root.is_dir() or not core_path.is_dir() or not is_within(core_path, root):
        raise AuditError(f"Core directory {core_dir!r} does not exist under {root}")
    if declared_core.is_symlink():
        raise AuditError(
            "a symlinked Core root needs platform review; refusing a vacuous scan"
        )
    files = _iter_files(root)
    python_files = [path for path in files if path.suffix == ".py"]
    scan = scan_python_files(root, core_dir, python_files)
    package_parent, flat_root = import_roots(root, core_dir)
    return {
        "schema": SCHEMA,
        "audit_only": True,
        "core_dir": core_dir,
        "import_namespace": "core",
        "import_roots": {
            "package_parent": os.path.relpath(package_parent, root),
            "flat_core_root": os.path.relpath(flat_root, root),
        },
        "files": {
            "core_total": sum(
                inside_core(rel_path(path, root), core_dir) for path in files
            ),
            "core_production_py": scan["core_production_py"],
            "core_test_py": scan["core_test_py"],
            "missing_required_runtime_paths": [
                name
                for name in REQUIRED_RUNTIME_PATHS
                if not (core_path / name).is_file()
            ],
        },
        "imports": scan["imports"],
        "path_coupling": scan["path_coupling"],
        "assets": _asset_inventory(files, root, core_dir),
        "external_legacy_core_references": _external_path_references(
            files, root, core_dir
        ),
        "deployment": _deployment_audit(root),
        "parse_errors": scan["parse_errors"],
        "limitations": [
            "Static import reachability is not a production boot test.",
            "Try/except and lazy imports still require Python 3.12 runtime verification.",
            "Render dashboard rootDir, Docker context, and start-command overrides are external evidence.",
            "Public-surface and ownership approval are manual governance gates.",
        ],
    }


def render_summary(report: dict[str, Any]) -> str:
    files = report["files"]
    imports = report["imports"]
    coupling = report["path_coupling"]
    external = report["external_legacy_core_references"]["references_by_category"]
    lines = [
        f"Core runtime move audit (schema {report['schema']}, audit-only)",
        f"- core_dir: {report['core_dir']} · namespace: {report['import_namespace']}",
        (
            f"- import roots: package_parent={report['import_roots']['package_parent']} · "
            f"flat_core_root={report['import_roots']['flat_core_root']}"
        ),
        (
            f"- Core Python: {files['core_production_py']} production · "
            f"{files['core_test_py']} test · missing required paths: "
            f"{len(files['missing_required_runtime_paths'])}"
        ),
        (
            f"- imports: {imports['core_bare_imports_production']} production flat across "
            f"{imports['core_bare_unique_roots_production']} roots · "
            f"{imports['namespaced_core_imports_production_core']} production core.* · "
            f"unresolved={len(imports['unresolved_static_core_imports'])}"
        ),
        (
            f"- namespace aliases: {coupling['sys_modules_alias_operations']} operations across "
            f"{coupling['sys_modules_alias_files']} files · "
            f"layout collisions={imports['layout_root_collisions']}"
        ),
        (
            f"- ancestor coupling: {coupling['production_external_ancestor_references']} external / "
            f"{coupling['production_ancestor_references']} production "
            f"({coupling['production_external_ancestor_files']} files) · "
            f"dynamic calls={coupling['dynamic_import_calls_production']}"
        ),
        f"- runtime asset candidates: {report['assets']['runtime_candidate_count']}",
        "- external literal core/ references: "
        + ", ".join(f"{key}={value}" for key, value in external.items()),
        f"- parse errors: {len(report['parse_errors'])}",
    ]
    deployment = report["deployment"]
    if deployment.get("status") == "inspected":
        lines.append(
            "- Core family absent from render.yaml: "
            + ", ".join(deployment["core_family_not_in_render_blueprint"])
        )
    lines.append(
        "Verdict: measurement complete; this is NOT approval for a destructive move."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", action="store_true", required=True)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--core-dir", default="core")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        report = audit_repository(args.root, args.core_dir)
    except AuditError as exc:
        print(f"core_runtime_move_audit: ERROR: {exc}", file=sys.stderr)
        return 2
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    print(
        encoded if args.json else render_summary(report), end="" if args.json else "\n"
    )
    return 1 if report["parse_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
