"""Offline Phase 7 tooling/config relocation audit for issue #2297.

Measures callers, authority dependencies, path depth and scanner coverage. It
never moves files and never treats the Phase 1 proposal as move approval.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from tooling_layout_policy_support import (
    POLICY_FILES,
    active_rel,
    compact_report,
    config_example_audit,
    literal_assignment,
    prefix_count,
    regex_assignment,
    scanner_coverage,
)
from tooling_layout_scan_support import (
    AuditError,
    MoveSpec,
    authority_closure,
    inside,
    literal_callers,
    read_text_index,
    scan_python,
    spec_for,
    walk_files,
)

DEFAULT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SPECS = (
    MoveSpec("ci", "scripts/ci", "tooling/ci", "ci"),
    MoveSpec("ops", "scripts/ops", "tooling/ops", "ops"),
    MoveSpec("golden-eval", "evals/golden", "tooling/evals/golden"),
)
AUTHORITY_SEEDS = (
    "scripts/ci/tiny_brain_pr_guard.py",
    ".github/scripts/constitution/gates.py",
    "scripts/ci/landing_decision_compose.py",
    "scripts/ci/owner_approval.py",
    "scripts/ci/code_budget_policy.py",
    "scripts/ci/code_budget_landing.py",
    "scripts/ci/pr_github_status_labels.py",
    "scripts/ci/merge_gate.py",
)
RETAINED_SCRIPT_ROOTS = {
    "runtime": "shared Render/Gateway/Tower secret bootstrap; separate runtime owner",
}


def _load_ownership(root: Path) -> dict[str, Any]:
    path = root / "config/ci/reorg_2297_ownership_manifest.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AuditError(f"cannot load ownership manifest: {exc}") from exc
    if data.get("issue") != 2297 or not isinstance(data.get("surfaces"), list):
        raise AuditError("ownership manifest has an unsupported schema")
    return data


def _caller_category(rel: str) -> str:
    parts = PurePosixPath(rel).parts
    if rel.startswith(".github/workflows/"):
        return "workflow"
    if (
        rel.startswith(("docs/generated/", "config/ci/"))
        or "baseline" in rel
        or rel.endswith("registry.json")
    ):
        return "generated_or_baseline"
    if (
        rel == "render.yaml"
        or rel.startswith(("infrastructure/", "config/"))
        or "Dockerfile" in rel
    ):
        return "runtime_deploy_config"
    if "tests" in parts or PurePosixPath(rel).name.startswith("test_"):
        return "test"
    if rel.startswith(("docs/", "README", "AGENTS.md")):
        return "documentation"
    if rel.endswith((".py", ".sh", ".ts", ".js", ".yml", ".yaml")):
        return "code_or_config"
    return "other"


def _mapping_files(
    files: list[Path], root: Path, spec: MoveSpec
) -> tuple[str, list[str]]:
    source_present = (root / spec.source).is_dir()
    destination_present = (root / spec.destination).is_dir()
    if source_present:
        active = spec.source
    elif destination_present:
        active = spec.destination
    else:
        raise AuditError(f"neither {spec.source} nor {spec.destination} exists")
    selected = [
        path.relative_to(root).as_posix()
        for path in files
        if inside(path.relative_to(root).as_posix(), active)
    ]
    if destination_present and source_present:
        selected.extend(
            path.relative_to(root).as_posix()
            for path in files
            if inside(path.relative_to(root).as_posix(), spec.destination)
        )
    return active, sorted(set(selected))


def _entrypoint_rows(
    spec: MoveSpec,
    records: dict[str, dict[str, Any]],
    callers: dict[str, list[dict[str, Any]]],
    imports: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    imported_by: dict[str, list[str]] = {}
    for row in imports:
        if row["mapping"] == spec.id and row["target"] and row["external"]:
            imported_by.setdefault(row["target"], []).append(row["caller"])
    rows = []
    for canonical, row in sorted(records.items()):
        if not row["entrypoint"] and not row["shebang"] and not row["executable"]:
            continue
        literal = callers.get(canonical, [])
        rows.append(
            {
                "path": canonical,
                "actual_path": row["actual_path"],
                "entrypoint": row["entrypoint"],
                "shebang": row["shebang"],
                "executable": row["executable"],
                "literal_callers": literal,
                "caller_categories": dict(
                    Counter(_caller_category(item["caller"]) for item in literal)
                ),
                "namespaced_importers": sorted(set(imported_by.get(canonical, []))),
            }
        )
    return rows


def _mapping_report(
    root: Path,
    files: list[Path],
    texts: dict[str, str],
    ownership: dict[str, Any],
    spec: MoveSpec,
    specs: tuple[MoveSpec, ...],
    scanned: dict[str, Any],
    callers: dict[str, list[dict[str, Any]]],
    policy: dict[str, str | None],
) -> dict[str, Any]:
    active, selected = _mapping_files(files, root, spec)
    rows = ownership.get(spec.source, {})
    records = scanned["records"][spec.id]
    imports = [row for row in scanned["imports"] if row["mapping"] == spec.id]
    external_imports = [row for row in imports if row["external"]]
    entrypoints = _entrypoint_rows(spec, records, callers, imports)
    external_texts = {
        rel: text
        for rel, text in texts.items()
        if (spec_for(rel, specs) is None or spec_for(rel, specs).id != spec.id)
    }
    ancestors = [item for row in records.values() for item in row["ancestors"]]
    exact_callers = [item for path in records for item in callers.get(path, [])]
    moved = active == spec.destination and not (root / spec.source).exists()
    stale_forms = Counter(
        _caller_category(item["caller"])
        for item in exact_callers
        if moved and item["form"] == "source"
    )
    return {
        "id": spec.id,
        "source": spec.source,
        "destination": spec.destination,
        "active_root": active,
        "source_present": (root / spec.source).is_dir(),
        "destination_present": (root / spec.destination).is_dir(),
        "disposition": rows.get("disposition", "unmapped_hold"),
        "responsibility": rows.get(
            "responsibility", "UNASSIGNED - owner decision required"
        ),
        "directory_depth_delta": len(PurePosixPath(spec.destination).parts)
        - len(PurePosixPath(spec.source).parts),
        "files": len(selected),
        "python_files": sum(path.endswith(".py") for path in selected),
        "entrypoint_or_launcher_files": len(entrypoints),
        "entrypoints": entrypoints,
        "entrypoints_without_literal_or_namespaced_caller": [
            row["path"]
            for row in entrypoints
            if not row["literal_callers"] and not row["namespaced_importers"]
        ],
        "external_prefix_reference_occurrences": sum(
            prefix_count(text, spec.source) for text in external_texts.values()
        ),
        "external_prefix_reference_files": sum(
            prefix_count(text, spec.source) > 0 for text in external_texts.values()
        ),
        "destination_prefix_reference_occurrences": sum(
            prefix_count(text, spec.destination) for text in external_texts.values()
        ),
        "exact_caller_categories": dict(
            Counter(_caller_category(item["caller"]) for item in exact_callers)
        ),
        "legacy_exact_callers_after_move_by_category": dict(stale_forms),
        "legacy_potential_launch_references_after_move": {
            category: count
            for category, count in stale_forms.items()
            if category in {"workflow", "runtime_deploy_config", "code_or_config"}
        },
        "unresolved_legacy_imports_after_move": [
            row for row in imports if moved and not row["resolved"]
        ],
        "external_namespaced_imports": len(external_imports),
        "external_namespaced_importer_files": len(
            {row["caller"] for row in external_imports}
        ),
        "ancestor_expressions": len(ancestors),
        "stable_ancestor_expressions": sum(item["stable"] for item in ancestors),
        "drifting_ancestor_expressions": [
            item for item in ancestors if not item["stable"]
        ],
        "scanner_coverage": scanner_coverage(root, texts, spec, specs, policy),
    }


def _unmapped_scripts(
    root: Path,
    files: list[Path],
    specs: tuple[MoveSpec, ...],
    entrypoints: set[str],
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for path in files:
        rel = path.relative_to(root).as_posix()
        parts = PurePosixPath(rel).parts
        if len(parts) < 2 or parts[0] != "scripts" or spec_for(rel, specs):
            continue
        area = parts[1] if len(parts) > 2 else "<root_files>"
        if area in RETAINED_SCRIPT_ROOTS:
            continue
        row = result.setdefault(area, {"files": 0, "python_files": 0, "entrypoints": 0})
        row["files"] += 1
        row["python_files"] += rel.endswith(".py")
        row["entrypoints"] += rel in entrypoints
    return {
        "disposition": "unmapped_hold_not_approved_for_wholesale_move",
        "areas": dict(sorted(result.items())),
        "retained": RETAINED_SCRIPT_ROOTS,
    }


def _authority_report(
    root: Path,
    specs: tuple[MoveSpec, ...],
    edges: dict[str, set[str]],
    seeds: Iterable[str],
) -> dict[str, Any]:
    seeds = tuple(seeds)
    report = authority_closure(edges, seeds)
    report["active_seed_paths"] = {
        seed: active_rel(root, seed, specs) for seed in seeds
    }
    report["missing_seeds"] = [
        seed for seed, actual in report["active_seed_paths"].items() if actual is None
    ]
    canonical_guard = "scripts/ci/tiny_brain_pr_guard.py"
    guard_rel = active_rel(root, canonical_guard, specs)
    gate_paths = set(literal_assignment(root, guard_rel or "", "GATE_PATHS", set()))
    gate_lists = set(
        literal_assignment(root, guard_rel or "", "GATE_LIST_PATHS", set())
    )
    declared = sorted(gate_paths | gate_lists)
    report.update(
        {
            "guard_policy_found": guard_rel is not None,
            "declared_gate_paths": declared,
            "missing_declared_gate_paths": [
                path for path in declared if not (root / path).is_file()
            ],
            "move_sensitive_gate_paths": [
                path for path in declared if spec_for(path, specs) is not None
            ],
        }
    )
    return report


def _vacuous_policy_checks(
    root: Path, policy: dict[str, str | None], authority: dict[str, Any]
) -> list[str]:
    probes = (
        ("scripts/ci/bandit_sast_guard.py", "SCAN_TARGETS"),
        ("scripts/ci/bandit_sast_guard.py", "ENFORCED_PREFIXES"),
        ("scripts/ci/boundary_sanitization_guard.py", "APPROVED_TOP_LEVEL_DIRS"),
        ("scripts/ci/run_guards.py", "WATCH_PATHS"),
    )
    empty = [
        f"{rel}:{name}"
        for rel, name in probes
        if not literal_assignment(root, policy[rel] or "", name, None)
    ]
    if not regex_assignment(
        root,
        policy["scripts/ci/architecture_gap_guardian.py"] or "",
        "_PY_PATH_TOKEN_RE",
    ):
        empty.append("scripts/ci/architecture_gap_guardian.py:_PY_PATH_TOKEN_RE")
    if not authority["declared_gate_paths"]:
        empty.append("scripts/ci/tiny_brain_pr_guard.py:GATE_PATHS")
    return empty


def audit_repository(
    root: Path,
    specs: tuple[MoveSpec, ...] = DEFAULT_SPECS,
    authority_seeds: Iterable[str] = AUTHORITY_SEEDS,
) -> dict[str, Any]:
    root = root.resolve()
    manifest = _load_ownership(root)
    ownership = {row["current"].rstrip("/"): row for row in manifest["surfaces"]}
    files = walk_files(root)
    texts, skipped = read_text_index(root, files)
    scanned = scan_python(root, files, specs)
    callers = literal_callers(texts, files, root, specs)
    policy = {rel: active_rel(root, rel, specs) for rel in POLICY_FILES}
    mappings = [
        _mapping_report(
            root, files, texts, ownership, spec, specs, scanned, callers, policy
        )
        for spec in specs
    ]
    seeds = tuple(authority_seeds)
    authority = _authority_report(root, specs, scanned["edges"], seeds)
    missing_policy = [rel for rel, actual in policy.items() if actual is None]
    if (
        any(spec.source == "scripts/ci" for spec in specs)
        and not authority["guard_policy_found"]
    ):
        missing_policy.append("scripts/ci/tiny_brain_pr_guard.py")
    vacuous = _vacuous_policy_checks(root, policy, authority)
    script_entrypoints = set(scanned["entrypoints"])
    approved = all(row["disposition"] == "approved" for row in mappings)
    return {
        "schema": 1,
        "issue": 2297,
        "phase": 7,
        "audit_only": True,
        "ownership_status": manifest.get("status"),
        "ownership_base_sha": manifest.get("base_sha"),
        "move_approved": approved,
        "sync_work": manifest.get("sync_work"),
        "mappings": mappings,
        "authority": authority,
        "missing_policy_files": missing_policy,
        "vacuous_policy_checks": vacuous,
        "config_examples": config_example_audit(root, files),
        "unmapped_scripts": _unmapped_scripts(root, files, specs, script_entrypoints),
        "required_roots": {
            ".github": ownership.get(".github", {}).get("disposition"),
            "config": ownership.get("config", {}).get("disposition"),
            "public-mirror": ownership.get("public-mirror", {}).get("disposition"),
        },
        "dynamic_script_imports": scanned["dynamic_imports"],
        "parse_errors": scanned["parse_errors"],
        "skipped_nontext_or_oversized_files": skipped,
        "limitations": [
            "Zero repository callers does not prove a recovery/manual tool is unused.",
            "Trusted-base authority closure is static local reachability, not live branch-protection evidence.",
            "Environment registry --check without its audit input verifies existing paths, not a full rebuild.",
            "Scanner coverage is measured statically; full CI and platform settings require separate evidence.",
        ],
    }


def render_summary(report: dict[str, Any]) -> str:
    lines = [
        "Phase 7 tooling/config audit (schema 1, audit-only)",
        f"- ownership: {report['ownership_status']} · move_approved={report['move_approved']}",
        (
            f"- authority closure: {report['authority']['reachable_file_count']} files · "
            f"missing seeds={report['authority']['missing_seeds']}"
        ),
    ]
    for row in report["mappings"]:
        coverage = row["scanner_coverage"]
        lines.append(
            f"- {row['id']}: {row['active_root']} ({row['disposition']}) · "
            f"files={row['files']} launchers={row['entrypoint_or_launcher_files']} · "
            f"external refs={row['external_prefix_reference_occurrences']} · "
            f"imports={row['external_namespaced_imports']} · "
            f"ancestor drift={len(row['drifting_ancestor_expressions'])} · "
            f"boundary={coverage['boundary_destination_approved']} "
            f"bandit={coverage['bandit_destination_scanned']}/"
            f"enforced={coverage['bandit_destination_fail_closed']}"
        )
    lines.append(
        f"- parse errors: {len(report['parse_errors'])} · "
        f"missing policy={len(report['missing_policy_files'])} · "
        f"vacuous checks={len(report['vacuous_policy_checks'])} · "
        f"config findings={len(report['config_examples']['findings'])}"
    )
    lines.append("Verdict: measurement complete; unapproved destinations remain HOLD.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", action="store_true", required=True)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--compact",
        action="store_true",
        help="omit repeated per-entrypoint caller line arrays in emitted JSON",
    )
    parser.add_argument("--require-approved", action="store_true")
    parser.add_argument(
        "--authority-seed",
        action="append",
        help="override authority seeds (repeatable; mainly for hermetic fixtures)",
    )
    args = parser.parse_args(argv)
    try:
        report = audit_repository(
            args.root,
            authority_seeds=args.authority_seed or AUTHORITY_SEEDS,
        )
    except AuditError as exc:
        print(f"tooling_layout_audit: ERROR: {exc}", file=sys.stderr)
        return 2
    emitted = compact_report(report) if args.compact else report
    encoded = json.dumps(emitted, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    print(
        encoded if args.json else render_summary(report), end="" if args.json else "\n"
    )
    if (
        report["missing_policy_files"]
        or report["vacuous_policy_checks"]
        or report["authority"]["missing_seeds"]
    ):
        return 2
    if (
        report["parse_errors"]
        or report["config_examples"]["findings"]
        or (args.require_approved and not report["move_approved"])
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
