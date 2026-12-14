"""Read-only-by-default Phase 8 candidate and combined-tree preflight (#2297)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from layout_integration_git_support import (
    GitRepo,
    PreflightError,
    load_manifest,
    unapproved_surfaces,
)
from layout_integration_overlay import (
    audit_overlay_violations,
    audit_pinned_base_render,
    materialize_audit_overlay,
    simulate_observed_overlay,
)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = ROOT / "docs/architecture/LAYOUT_INTEGRATION_2297_CANDIDATES.json"


def _add(report: dict[str, Any], blocker: str, *, skip: bool = False) -> None:
    if blocker not in report["technical_blockers"]:
        report["technical_blockers"].append(blocker)
    if skip and blocker not in report["simulation_skip_reasons"]:
        report["simulation_skip_reasons"].append(blocker)
        report["skip_observed_apply"] = True


def _candidate_shell(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "phase": row.get("phase"),
        "plan_role": row.get("plan_role"),
        "pr": row.get("pr"),
        "head_sha": row["head_sha"],
        "declared_base_sha": row["declared_base_sha"],
        "base_ref": row.get("base_ref"),
        "change_class": row["change_class"],
        "move_sensitive": row["move_sensitive"],
        "observed_draft": row.get("observed_draft"),
        "technical_blockers": list(row.get("known_blockers", [])),
        "governance_blockers": (
            ["observed_non_draft_pr"] if row.get("observed_draft") is False else []
        ),
        "operational_errors": [],
        "simulation_skip_reasons": [],
        "skip_observed_apply": False,
        "actual_changes": {},
        "declared_incremental_changes": {},
    }


def _tree_drift(own: dict[str, str], actual: dict[str, str]) -> list[str]:
    paths = set(own) | set(actual)
    return sorted(path for path in paths if own.get(path) != actual.get(path))


def _load_ownership(repo: GitRepo, manifest: dict[str, Any]) -> dict[str, Any]:
    rel = manifest["ownership_manifest_path"]
    try:
        ownership = json.loads(repo.read_blob(manifest["integration_base_sha"], rel))
    except (json.JSONDecodeError, PreflightError) as exc:
        raise PreflightError(f"cannot load pinned ownership manifest: {exc}") from exc
    if ownership.get("issue") != 2297 or not isinstance(
        ownership.get("surfaces"), list
    ):
        raise PreflightError("pinned ownership manifest has an unsupported schema")
    return ownership


def _audit_candidates(
    repo: GitRepo, manifest: dict[str, Any], surfaces: list[dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    base = manifest["integration_base_sha"]
    protected = set(manifest["protected_paths"])
    overlay_ids = set(manifest["audit_overlay_set"])
    stack_members = {
        member for stack in manifest.get("stacks", []) for member in stack["members"]
    }
    reports: dict[str, dict[str, Any]] = {}
    if not repo.has_commit(base):
        raise PreflightError(f"integration base object is missing: {base}")
    for row in manifest["candidates"]:
        report = _candidate_shell(row)
        reports[row["id"]] = report
        missing = [
            label
            for label, sha in (
                ("head", row["head_sha"]),
                ("declared_base", row["declared_base_sha"]),
            )
            if not repo.has_commit(sha)
        ]
        if missing:
            report["operational_errors"] = [
                f"missing_{label}_commit" for label in missing
            ]
            report["skip_observed_apply"] = True
            continue
        own = repo.changes(row["declared_base_sha"], row["head_sha"])
        actual = repo.changes(base, row["head_sha"])
        report["declared_incremental_changes"] = own
        report["actual_changes"] = actual
        report["actual_change_count"] = len(actual)
        allowed_special = set(manifest.get("allowed_special_mode_paths", []))
        special = repo.special_entry_modes(
            row["head_sha"],
            [path for path, status in actual.items() if status != "D"],
        )
        report["special_mode_entries"] = special
        for path, mode in sorted(special.items()):
            if path not in allowed_special:
                _add(
                    report,
                    f"special_mode_entry_requires_review:{mode}:{path}",
                    skip=True,
                )
        deleted_protected = sorted(
            path
            for path, status in actual.items()
            if status == "D" and path in protected
        )
        report["protected_path_deletions"] = deleted_protected
        for path in deleted_protected:
            _add(report, f"protected_path_deletion:{path}", skip=True)
        if row["move_sensitive"]:
            blocked = unapproved_surfaces(actual, surfaces)
            report["unapproved_surfaces"] = blocked
            for surface in blocked:
                _add(report, f"ownership_or_boundary_unapproved:{surface}")
        if row["id"] not in stack_members or row.get("base_ref") == "main":
            drift = _tree_drift(own, actual)
            report["declared_vs_integration_tree_drift"] = drift
            if row["declared_base_sha"] != base and drift:
                _add(report, "declared_base_vs_integration_tree_drift", skip=True)
            integrated = repo.is_ancestor(base, row["head_sha"])
            report["integration_base_is_ancestor"] = integrated
            if not integrated:
                _add(report, "integration_base_ancestry_unproven_or_false", skip=True)
        if row["id"] in overlay_ids:
            for violation in audit_overlay_violations(actual, manifest):
                _add(report, violation)
    return reports, stack_members


def _audit_stacks(
    repo: GitRepo, manifest: dict[str, Any], reports: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    base = manifest["integration_base_sha"]
    by_id = {row["id"]: row for row in manifest["candidates"]}
    results = []
    for stack in manifest.get("stacks", []):
        members = stack["members"]
        terminal_id = stack["terminal"]
        terminal = reports[terminal_id]
        rows = []
        previous = None
        for cid in members:
            row = by_id[cid]
            report = reports[cid]
            if report["operational_errors"] or terminal["operational_errors"]:
                rows.append({"candidate": cid, "status": "OPERATIONAL_ERROR"})
                previous = row
                continue
            expected_base = previous["head_sha"] if previous else base
            declared_fresh = row["declared_base_sha"] == expected_base
            if not declared_fresh:
                _add(report, f"stale_declared_base_expected:{expected_base}")
                _add(terminal, f"stack_member_declared_base_stale:{cid}", skip=True)
            contained = repo.is_ancestor(
                row["head_sha"], by_id[terminal_id]["head_sha"]
            )
            if not contained:
                _add(terminal, f"terminal_missing_current_member_head:{cid}", skip=True)
            rows.append(
                {
                    "candidate": cid,
                    "head_sha": row["head_sha"],
                    "expected_declared_base": expected_base,
                    "declared_base_fresh": declared_fresh,
                    "current_head_contained_in_terminal": contained,
                }
            )
            previous = row
        integrated = repo.is_ancestor(base, by_id[terminal_id]["head_sha"])
        if not integrated:
            _add(
                terminal,
                "terminal_integration_base_ancestry_unproven_or_false",
                skip=True,
            )
        results.append(
            {
                "id": stack["id"],
                "terminal": terminal_id,
                "terminal_contains_integration_base": integrated,
                "members": rows,
                "reconciled": all(
                    row.get("declared_base_fresh")
                    and row.get("current_head_contained_in_terminal")
                    for row in rows
                )
                and integrated,
            }
        )
    return results


def _audit_consolidations(
    repo: GitRepo, manifest: dict[str, Any], reports: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    by_id = {row["id"]: row for row in manifest["candidates"]}
    results = []
    for item in manifest.get("consolidations", []):
        target_id = item["target_candidate"]
        terminal_id = item["terminal_candidate"]
        target_paths = {
            path: repo.blob_exists(by_id[target_id]["head_sha"], path)
            for path in item["required_paths"]
        }
        terminal_paths = {
            path: repo.blob_exists(by_id[terminal_id]["head_sha"], path)
            for path in item["required_paths"]
        }
        for path, present in target_paths.items():
            if not present:
                _add(reports[target_id], f"consolidated_path_missing_in_target:{path}")
        for path, present in terminal_paths.items():
            if not present:
                _add(
                    reports[terminal_id],
                    f"consolidated_path_missing_in_terminal:{path}",
                    skip=True,
                )
        results.append(
            {
                "source_pr": item["source_pr"],
                "source_state": item["source_state"],
                "target_candidate": target_id,
                "terminal_candidate": terminal_id,
                "target_required_paths": target_paths,
                "terminal_required_paths": terminal_paths,
                "governance_blocker": item["governance_blocker"],
                "reconciled": all(target_paths.values())
                and all(terminal_paths.values()),
            }
        )
    return results


def _policy_for_path(path: str, policies: dict[str, Any]) -> list[str]:
    return [
        policy_id
        for policy_id, policy in policies.items()
        for prefix in policy.get("paths", [])
        if path == prefix or (prefix.endswith("/") and path.startswith(prefix))
    ]


def _overlap_and_artifact_plan(
    manifest: dict[str, Any], reports: dict[str, dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ids = [*manifest["observed_relocation_set"], *manifest["audit_overlay_set"]]
    policies = manifest["shared_artifact_policies"]
    owners: dict[str, list[str]] = {}
    statuses: dict[str, dict[str, str]] = {}
    for cid in ids:
        for path, status in reports[cid]["actual_changes"].items():
            owners.setdefault(path, []).append(cid)
            statuses.setdefault(path, {})[cid] = status
    overlaps = [
        {
            "path": path,
            "candidates": candidates,
            "statuses": statuses[path],
            "shared_policies": _policy_for_path(path, policies),
        }
        for path, candidates in sorted(owners.items())
        if len(candidates) > 1
    ]
    has_moves = any(reports[cid]["move_sensitive"] for cid in ids)
    plan = []
    for policy_id, policy in policies.items():
        touching = sorted(
            {cid for path in policy.get("paths", []) for cid in owners.get(path, [])}
        )
        plan.append(
            {
                "id": policy_id,
                "action": policy["action"],
                "paths": policy.get("paths", []),
                "touching_candidates": touching,
                "multi_candidate_overlap": len(touching) > 1,
                "combined_tree_action_required": has_moves,
                "reason": (
                    "Multiple candidates edit the same authority/artifact."
                    if len(touching) > 1
                    else "Cross-candidate moves can invalidate a single branch's generated or scanner view."
                ),
                "update_command_for_authorized_operator": policy.get("update_command"),
                "check_command": policy.get("check_command"),
            }
        )
    return overlaps, plan


def preflight(repo: GitRepo, manifest: dict[str, Any]) -> dict[str, Any]:
    ownership = _load_ownership(repo, manifest)
    reports, _ = _audit_candidates(repo, manifest, ownership["surfaces"])
    stacks = _audit_stacks(repo, manifest, reports)
    consolidations = _audit_consolidations(repo, manifest, reports)
    overlaps, artifact_plan = _overlap_and_artifact_plan(manifest, reports)
    all_operational = [
        f"{cid}:{error}"
        for cid, report in reports.items()
        for error in report["operational_errors"]
    ]
    audit_ids = manifest["audit_overlay_set"]
    integration_ids = [
        *manifest["observed_relocation_set"],
        *audit_ids,
        *(
            member
            for stack in manifest.get("stacks", [])
            for member in stack["members"]
        ),
    ]
    shallow = repo.is_shallow()
    return {
        "schema": 1,
        "issue": 2297,
        "phase": 8,
        "mode": "audit_preflight_no_moves_authorized",
        "integration_base_sha": manifest["integration_base_sha"],
        "observed_at": manifest["observed_at"],
        "ownership_status": ownership.get("status"),
        "git_shallow": shallow,
        "history_limitation": (
            "Negative ancestry is fail-closed and final integration requires an unshallow clone."
            if shallow
            else "Full local Git ancestry available."
        ),
        "operational_errors": all_operational,
        "candidates": reports,
        "stacks": stacks,
        "consolidations": consolidations,
        "path_overlaps": overlaps,
        "shared_artifact_plan": artifact_plan,
        "global_governance_blockers": manifest.get("global_governance_blockers", []),
        "audit_overlay_ready": not all_operational
        and all(
            not reports[cid]["technical_blockers"]
            and not reports[cid]["operational_errors"]
            for cid in audit_ids
        ),
        "candidate_set_technically_clean": not all_operational
        and all(not reports[cid]["technical_blockers"] for cid in set(integration_ids)),
        "observed_simulation_tree_verified": False,
        "authorized_combined_regeneration_verified": False,
        "combined_tree_verified": False,
        "ready_for_authorized_integration": False,
        "merge_ready": False,
        "unavailable_or_separate_checks": [
            "Live GitHub required-check/branch-protection settings",
            "Authorized combined-tree baseline regeneration (blocked until moves are approved)",
            "Full Python 3.12 and service runtime matrix",
            "Docker builds and Render deployment/dry-run",
        ],
    }


def _finalize_ready(report: dict[str, Any], manifest: dict[str, Any]) -> None:
    observed = report.get("observed_simulation")
    simulated = bool(
        observed
        and observed["complete_observed_tree"]
        and observed["render_blueprint"]["status"] == "PASS"
    )
    consolidation_governance_clean = all(
        not item.get("governance_blocker") for item in report["consolidations"]
    )
    governance_clean = (
        not report["global_governance_blockers"]
        and consolidation_governance_clean
        and all(
            not candidate["governance_blockers"]
            for candidate in report["candidates"].values()
        )
    )
    stacks_clean = all(stack["reconciled"] for stack in report["stacks"])
    consolidations_clean = all(item["reconciled"] for item in report["consolidations"])
    ownership_status = report["ownership_status"]
    ownership_concrete = isinstance(ownership_status, str) and bool(ownership_status)
    report["observed_simulation_tree_verified"] = simulated
    report["combined_tree_verified"] = bool(
        report["authorized_combined_regeneration_verified"]
    )
    report["ready_for_authorized_integration"] = bool(
        report["candidate_set_technically_clean"]
        and not report["git_shallow"]
        and simulated
        and governance_clean
        and stacks_clean
        and consolidations_clean
        and ownership_concrete
        and not str(ownership_status).startswith("proposal_only")
        and manifest.get("ownership_approved") is True
    )


def render_summary(report: dict[str, Any]) -> str:
    blocked = sum(
        bool(row["technical_blockers"]) for row in report["candidates"].values()
    )
    lines = [
        "Phase 8 layout integration preflight (schema 1, audit-only)",
        f"- base: {report['integration_base_sha']} · shallow={report['git_shallow']}",
        f"- candidates: {len(report['candidates'])} · blocked={blocked} · overlaps={len(report['path_overlaps'])}",
        (
            f"- stacks reconciled: {all(s['reconciled'] for s in report['stacks'])} · "
            f"consolidations reconciled: {all(c['reconciled'] for c in report['consolidations'])}"
        ),
        f"- audit overlay ready: {report['audit_overlay_ready']} · candidate set clean: {report['candidate_set_technically_clean']}",
        (
            f"- observed simulation verified: {report['observed_simulation_tree_verified']} · "
            f"authorized combined verified: {report['combined_tree_verified']}"
        ),
        f"- ready for authorized integration={report['ready_for_authorized_integration']} · merge_ready=False",
        f"- operational errors: {len(report['operational_errors'])}",
    ]
    if "audit_overlay" in report:
        overlay = report["audit_overlay"]
        lines.append(
            f"- audit overlay tree: {overlay['combined_tree_sha']} ({len(overlay['changed_files'])} files; NOT full Phase 2-7)"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--simulate-observed", action="store_true")
    parser.add_argument("--materialize-audit-overlay", type=Path)
    parser.add_argument("--require-audit-overlay-ready", action="store_true")
    parser.add_argument("--require-ready", action="store_true")
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        repo = GitRepo(args.repo)
        report = preflight(repo, manifest)
        report["base_render_blueprint"] = audit_pinned_base_render(
            repo, manifest["integration_base_sha"]
        )
        if args.simulate_observed and not report["operational_errors"]:
            report["observed_simulation"] = simulate_observed_overlay(
                repo, manifest, report["candidates"]
            )
        if args.materialize_audit_overlay:
            report["audit_overlay"] = materialize_audit_overlay(
                repo,
                manifest,
                report["candidates"],
                args.materialize_audit_overlay,
            )
        _finalize_ready(report, manifest)
    except PreflightError as exc:
        print(f"layout_integration_preflight: ERROR: {exc}", file=sys.stderr)
        return 2
    encoded = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    print(
        encoded if args.json else render_summary(report), end="" if args.json else "\n"
    )
    if report["operational_errors"]:
        return 2
    if args.require_audit_overlay_ready and not report["audit_overlay_ready"]:
        return 1
    if args.require_ready and not report["ready_for_authorized_integration"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
