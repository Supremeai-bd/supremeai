"""Offline Git and manifest primitives for Phase 8 integration preflight."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess  # nosec B404 - fixed argv git invocations only
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class PreflightError(RuntimeError):
    """Malformed input or unavailable evidence; never a clean preflight."""


def safe_repo_path(path: str) -> bool:
    candidate = PurePosixPath(path)
    return bool(
        path
        and not path.startswith(("/", "\\"))
        and "\\" not in path
        and ".." not in candidate.parts
        and "." not in candidate.parts
        and candidate.as_posix() == path.rstrip("/")
    )


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PreflightError(f"cannot read manifest: {exc}") from exc
    validate_manifest(manifest)
    return manifest


def validate_manifest(manifest: dict[str, Any]) -> None:
    if (
        manifest.get("schema") != 1
        or manifest.get("issue") != 2297
        or manifest.get("phase") != 8
        or not SHA_RE.fullmatch(str(manifest.get("integration_base_sha", "")))
    ):
        raise PreflightError("unsupported manifest header or integration base")
    rows = manifest.get("candidates")
    if not isinstance(rows, list) or not rows:
        raise PreflightError("candidates must be a non-empty list")
    base = manifest["integration_base_sha"]
    by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        cid = row.get("id")
        if not isinstance(cid, str) or not cid or cid in by_id:
            raise PreflightError(f"duplicate or invalid candidate id: {cid!r}")
        for field in ("head_sha", "declared_base_sha"):
            if not SHA_RE.fullmatch(str(row.get(field, ""))):
                raise PreflightError(f"{cid}: invalid {field}")
        if row.get("change_class") not in {"audit_only", "relocation", "contract_test"}:
            raise PreflightError(f"{cid}: invalid change_class")
        if not isinstance(row.get("move_sensitive"), bool):
            raise PreflightError(f"{cid}: move_sensitive must be boolean")
        if row.get("pr") is not None and (
            not isinstance(row.get("pr"), int) or row["pr"] <= 0
        ):
            raise PreflightError(f"{cid}: invalid PR number")
        by_id[cid] = row
    observed = manifest.get("observed_relocation_set", [])
    overlay = manifest.get("audit_overlay_set", [])
    if (
        not isinstance(observed, list)
        or not isinstance(overlay, list)
        or set(observed) & set(overlay)
    ):
        raise PreflightError("observed and audit overlay sets must be disjoint lists")
    for cid in [*observed, *overlay]:
        if cid not in by_id:
            raise PreflightError(f"unknown candidate in integration set: {cid}")
    for cid in overlay:
        row = by_id[cid]
        if (
            row["change_class"] != "audit_only"
            or row["move_sensitive"]
            or row["declared_base_sha"] != base
        ):
            raise PreflightError(f"{cid}: unsafe audit overlay declaration")
    protected = manifest.get("protected_paths", [])
    if not isinstance(protected, list) or any(
        not isinstance(path, str) or not safe_repo_path(path) for path in protected
    ):
        raise PreflightError("invalid protected_paths")
    allowed_special = manifest.get("allowed_special_mode_paths", [])
    if not isinstance(allowed_special, list) or any(
        not isinstance(path, str) or not safe_repo_path(path)
        for path in allowed_special
    ):
        raise PreflightError("invalid allowed_special_mode_paths")
    for stack in manifest.get("stacks", []):
        members = stack.get("members", [])
        terminal = stack.get("terminal")
        if not members or members[-1] != terminal or len(set(members)) != len(members):
            raise PreflightError(f"invalid stack ordering: {stack.get('id')}")
        if any(member not in by_id for member in members):
            raise PreflightError(f"unknown stack member in {stack.get('id')}")
        if terminal not in observed:
            raise PreflightError(f"stack terminal must be in observed set: {terminal}")
    if not isinstance(manifest.get("shared_artifact_policies"), dict):
        raise PreflightError("shared_artifact_policies must be an object")


@dataclass
class GitResult:
    returncode: int
    stdout: str
    stderr: str


class GitRepo:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def run(
        self, *args: str, input_text: str | None = None, cwd: Path | None = None
    ) -> GitResult:
        command = ["git", "-C", str(cwd or self.root), *args]
        try:
            result = subprocess.run(
                command,
                input=input_text,
                text=True,
                encoding="utf-8",
                capture_output=True,
                check=False,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PreflightError(
                f"git execution failed: {type(exc).__name__}: {exc}"
            ) from exc
        return GitResult(result.returncode, result.stdout, result.stderr)

    def require(self, *args: str, **kwargs: Any) -> str:
        result = self.run(*args, **kwargs)
        if result.returncode:
            raise PreflightError(
                f"git {' '.join(args[:3])} failed ({result.returncode}): "
                f"{result.stderr.strip()[:1200]}"
            )
        return result.stdout

    def has_commit(self, sha: str) -> bool:
        return self.run("cat-file", "-e", f"{sha}^{{commit}}").returncode == 0

    def is_shallow(self) -> bool:
        return self.require("rev-parse", "--is-shallow-repository").strip() == "true"

    def changes(self, base: str, head: str) -> dict[str, str]:
        result = self.run("diff", "--name-status", "--no-renames", "-z", base, head)
        if result.returncode:
            raise PreflightError(
                f"cannot diff {base[:10]}..{head[:10]}: {result.stderr.strip()[:800]}"
            )
        tokens = result.stdout.split("\0")
        changes: dict[str, str] = {}
        index = 0
        while index < len(tokens):
            header = tokens[index]
            index += 1
            if not header:
                continue
            if "\t" in header:
                status, path = header.split("\t", 1)
            else:
                status = header
                if index >= len(tokens):
                    raise PreflightError("malformed git --name-status -z output")
                path = tokens[index]
                index += 1
            if status not in {"A", "M", "D", "T"} or not safe_repo_path(path):
                raise PreflightError(
                    f"unsupported or unsafe git change: {status} {path!r}"
                )
            changes[path] = status
        return changes

    def special_entry_modes(self, head: str, paths: Iterable[str]) -> dict[str, str]:
        selected = sorted(set(paths))
        if not selected:
            return {}
        output = self.require("ls-tree", "-z", head, "--", *selected)
        special: dict[str, str] = {}
        for record in output.split("\0"):
            if not record:
                continue
            metadata, path = record.split("\t", 1)
            mode = metadata.split(" ", 1)[0]
            if mode not in {"100644", "100755"}:
                special[path] = mode
        return special

    def patch(self, base: str, head: str) -> str:
        return self.require("diff", "--binary", "--full-index", base, head)

    def blob_exists(self, head: str, path: str) -> bool:
        if not safe_repo_path(path):
            raise PreflightError(f"unsafe blob path: {path!r}")
        return self.run("cat-file", "-e", f"{head}:{path}").returncode == 0

    def read_blob(self, head: str, path: str) -> str:
        if not safe_repo_path(path):
            raise PreflightError(f"unsafe blob path: {path!r}")
        return self.require("show", f"{head}:{path}")

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        result = self.run("merge-base", "--is-ancestor", ancestor, descendant)
        if result.returncode == 0:
            return True
        if result.returncode == 1:
            return False
        raise PreflightError(
            f"ancestry unavailable for {ancestor[:10]} -> {descendant[:10]}: "
            f"{result.stderr.strip()[:500]}"
        )

    def worktree_add(self, destination: Path, base: str) -> None:
        self.require("worktree", "add", "--detach", str(destination), base)

    def worktree_remove(self, destination: Path) -> None:
        self.run("worktree", "remove", "--force", str(destination))
        self.run("worktree", "prune")

    def apply_patch(self, worktree: Path, patch: str) -> None:
        checked = self.run(
            "apply", "--index", "--check", "-", input_text=patch, cwd=worktree
        )
        if checked.returncode:
            raise PreflightError(f"patch check failed: {checked.stderr.strip()[:1600]}")
        applied = self.run(
            "apply",
            "--index",
            "--whitespace=nowarn",
            "-",
            input_text=patch,
            cwd=worktree,
        )
        if applied.returncode:
            raise PreflightError(f"patch apply failed: {applied.stderr.strip()[:1600]}")

    def combined_tree_sha(self, worktree: Path) -> str:
        self.require("diff", "--check", cwd=worktree)
        self.require("diff", "--exit-code", cwd=worktree)
        tree = self.require("write-tree", cwd=worktree).strip()
        if not SHA_RE.fullmatch(tree):
            raise PreflightError("git write-tree returned an invalid tree id")
        return tree


def surface_for(path: str, surfaces: list[dict[str, Any]]) -> dict[str, str]:
    matches = []
    for row in surfaces:
        current = str(row.get("current", "")).rstrip("/")
        if current and (path == current or path.startswith(current + "/")):
            matches.append((len(PurePosixPath(current).parts), row))
    if not matches:
        return {"id": "unmapped", "disposition": "unmapped_hold"}
    row = max(matches, key=lambda item: item[0])[1]
    return {
        "id": str(row.get("id", "unknown")),
        "disposition": str(row.get("disposition", "unknown")),
    }


def unapproved_surfaces(
    changes: dict[str, str], surfaces: list[dict[str, Any]]
) -> list[str]:
    """Only structural A/D/T changes request a surface move; M records are consumers."""
    blocked = set()
    for path, status in changes.items():
        if status not in {"A", "D", "T"}:
            continue
        surface = surface_for(path, surfaces)
        if surface["id"] == "unmapped" and (
            path.startswith("docs/") or "/" not in path
        ):
            continue
        if surface["disposition"] in {"not_approved", "unmapped_hold", "deferred"}:
            identity = (
                f"unmapped:{path.split('/', 1)[0]}"
                if surface["id"] == "unmapped"
                else surface["id"]
            )
            blocked.add(f"{identity}:{surface['disposition']}")
    return sorted(blocked)


def patch_digest(patches: Iterable[str]) -> str:
    digest = hashlib.sha256()
    for patch in patches:
        digest.update(patch.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def path_is_inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False
