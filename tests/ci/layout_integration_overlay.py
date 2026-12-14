"""Isolated, non-publishing tree overlays for Phase 8 verification."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from layout_integration_git_support import (
    GitRepo,
    PreflightError,
    patch_digest,
    path_is_inside,
)
from layout_integration_render_support import audit_render_tree

AUDIT_ROOTS = ("tests/", "docs/architecture/")


def _shared_paths(manifest: dict[str, Any]) -> list[str]:
    return [
        path
        for policy in manifest["shared_artifact_policies"].values()
        for path in policy.get("paths", [])
    ]


def audit_overlay_violations(
    changes: dict[str, str], manifest: dict[str, Any]
) -> list[str]:
    protected = set(manifest["protected_paths"]) | set(_shared_paths(manifest))
    violations = []
    for path, status in sorted(changes.items()):
        if status == "D":
            violations.append(f"audit overlay deletion forbidden:{path}")
        if not path.startswith(AUDIT_ROOTS) or not path.endswith((".py", ".json")):
            violations.append(f"audit overlay path forbidden:{path}")
        if path in protected or any(
            path.startswith(prefix) for prefix in protected if prefix.endswith("/")
        ):
            violations.append(f"audit overlay shared/protected path forbidden:{path}")
    return violations


def materialize_audit_overlay(
    repo: GitRepo,
    manifest: dict[str, Any],
    reports: dict[str, dict[str, Any]],
    destination: Path,
) -> dict[str, Any]:
    destination = destination.resolve()
    if path_is_inside(destination, repo.root) or destination == repo.root:
        raise PreflightError(
            "audit overlay destination must be outside the source repository"
        )
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise PreflightError(
            "audit overlay destination must be a new/empty real directory"
        )
    if destination.exists() and any(destination.iterdir()):
        raise PreflightError("refusing non-empty audit overlay destination")
    ids = manifest["audit_overlay_set"]
    by_id = {row["id"]: row for row in manifest["candidates"]}
    patches: list[str] = []
    for cid in ids:
        report = reports[cid]
        if report["operational_errors"] or report["technical_blockers"]:
            raise PreflightError(
                f"{cid}: audit overlay candidate is not technically clean"
            )
        violations = audit_overlay_violations(report["actual_changes"], manifest)
        if violations:
            raise PreflightError(f"{cid}: {'; '.join(violations)}")
        patches.append(
            repo.patch(manifest["integration_base_sha"], by_id[cid]["head_sha"])
        )
    removed_empty = False
    if destination.exists():
        destination.rmdir()
        removed_empty = True
    added = False
    try:
        repo.worktree_add(destination, manifest["integration_base_sha"])
        added = True
        for patch in patches:
            repo.apply_patch(destination, patch)
        tree_sha = repo.combined_tree_sha(destination)
        render = audit_render_tree(destination, scope="audit_only_combined_overlay")
        changed = sorted(
            {path for cid in ids for path in reports[cid]["actual_changes"]}
        )
        return {
            "status": "MATERIALIZED",
            "scope": "audit_only_combined_tree_not_full_phase2_to_7_integration",
            "base_sha": manifest["integration_base_sha"],
            "combined_tree_sha": tree_sha,
            "candidates": ids,
            "changed_files": changed,
            "patch_sequence_sha256": patch_digest(patches),
            "destination": str(destination),
            "cleanup": f"git -C {repo.root} worktree remove --force {destination}",
            "render_blueprint": render,
            "governance_note": "Observed upstream non-draft PR state remains a governance blocker; it does not alter this offline tree digest.",
        }
    except Exception:
        if added:
            repo.worktree_remove(destination)
        elif removed_empty and not destination.exists():
            destination.mkdir(parents=True)
        raise


def audit_pinned_base_render(repo: GitRepo, base: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="phase8-base-render-") as temporary:
        worktree = Path(temporary) / "tree"
        added = False
        try:
            repo.worktree_add(worktree, base)
            added = True
            return audit_render_tree(worktree, scope=f"pinned_base:{base}")
        finally:
            if added:
                repo.worktree_remove(worktree)


def simulate_observed_overlay(
    repo: GitRepo,
    manifest: dict[str, Any],
    reports: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    ids = manifest["observed_relocation_set"]
    by_id = {row["id"]: row for row in manifest["candidates"]}
    steps: list[dict[str, Any]] = []
    patches: list[str] = []
    conflict = False
    with tempfile.TemporaryDirectory(prefix="phase8-observed-") as temporary:
        worktree = Path(temporary) / "tree"
        added = False
        try:
            repo.worktree_add(worktree, manifest["integration_base_sha"])
            added = True
            for cid in ids:
                report = reports[cid]
                if conflict:
                    steps.append(
                        {"candidate": cid, "status": "NOT_ATTEMPTED_AFTER_CONFLICT"}
                    )
                    continue
                if report["operational_errors"]:
                    steps.append({"candidate": cid, "status": "OPERATIONAL_ERROR"})
                    raise PreflightError(
                        f"{cid}: cannot simulate missing candidate evidence"
                    )
                if report["skip_observed_apply"]:
                    steps.append(
                        {
                            "candidate": cid,
                            "status": "SKIPPED_REBASE_OR_STACK_RECONCILIATION_REQUIRED",
                            "reasons": report["simulation_skip_reasons"],
                        }
                    )
                    continue
                patch = repo.patch(
                    manifest["integration_base_sha"], by_id[cid]["head_sha"]
                )
                try:
                    repo.apply_patch(worktree, patch)
                except PreflightError as exc:
                    conflict = True
                    steps.append(
                        {
                            "candidate": cid,
                            "status": "CONFLICT",
                            "error": str(exc)[:1400],
                        }
                    )
                    continue
                patches.append(patch)
                steps.append({"candidate": cid, "status": "APPLIED"})
            tree_sha = repo.combined_tree_sha(worktree)
            complete = all(step["status"] == "APPLIED" for step in steps)
            scope = (
                "observed_simulation_complete_unapproved"
                if complete
                else "observed_simulation_partial_unapproved"
            )
            render = audit_render_tree(worktree, scope=scope)
            if conflict:
                status = "CONFLICT_PARTIAL_TREE"
            elif complete:
                status = (
                    "COMPLETE_OBSERVED_TREE_RENDER_PASS"
                    if render["status"] == "PASS"
                    else "COMPLETE_OBSERVED_TREE_RENDER_FAIL"
                )
            else:
                status = "PARTIAL_REBASE_REQUIRED_NOT_COMBINED_VERDICT"
            return {
                "status": status,
                "scope": "unapproved_conflict_simulation_only",
                "complete_observed_tree": complete,
                "base_sha": manifest["integration_base_sha"],
                "tree_sha": tree_sha,
                "steps": steps,
                "applied_patch_sequence_sha256": patch_digest(patches),
                "render_blueprint": render,
                "limitation": "A partial tree PASS never verifies the full Phase 2-7 combined tree.",
            }
        finally:
            if added:
                repo.worktree_remove(worktree)
