"""Metadata-only Render blueprint checks for actual integration trees."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from layout_integration_git_support import safe_repo_path

COMMAND_ROOTS = (
    r"(?:scripts|docs|config|core|gateway|browser|infrastructure|tooling|evals)"
)
PARENT_COMMAND_PATH = re.compile(
    rf"(?<![A-Za-z0-9_./-])((?:\.\./)+(?:{COMMAND_ROOTS}/[A-Za-z0-9_./-]+|"
    r"graph\.json|pyproject\.toml|package\.json))"
)
ROOT_COMMAND_PATH = re.compile(
    rf"(?<![A-Za-z0-9_./-])({COMMAND_ROOTS}/[A-Za-z0-9_./-]+)"
)
ABSOLUTE_RENDER_PATH = re.compile(r"/opt/render/project/src/([A-Za-z0-9_./-]+)")
SECRET_NAME = re.compile(
    r"(?i)(secret|token|password|passwd|api[_-]?key|private[_-]?key|"
    r"client[_-]?secret|access[_-]?key|credential)"
)
LOCATOR_SUFFIXES = ("_PATH", "_FILE", "_DIR", "_URL", "_ID", "_NAME")
SAFE_VALUE = re.compile(
    r"^(?:$|<[^>]+>|\$\{[^}]+\}|__VAULT:[A-Z0-9_./:-]+|"
    r"(?i:your[_-].*|change[_-]?me.*|replace[_-].*|example.*|dummy.*|"
    r"placeholder.*|none|null|true|false|production|prod|local|supabase))$"
)


def _inside(root: Path, candidate: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _existing_path(root: Path, rel: str) -> bool:
    path = root / rel
    return _inside(root, path) and not path.is_symlink() and path.exists()


def _command_references(
    root: Path, service: str, root_dir: str, field: str, command: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    findings: list[dict[str, Any]] = []
    parent_refs: list[dict[str, Any]] = []
    absolute_refs: list[dict[str, Any]] = []
    fail_open = "|| true" in command or "|| echo" in command
    for match in PARENT_COMMAND_PATH.finditer(command):
        token = match.group(1).rstrip(".")
        resolved = (root / root_dir / token).resolve()
        rel = (
            resolved.relative_to(root.resolve()).as_posix()
            if _inside(root, resolved)
            else "<overflow>"
        )
        exists = rel != "<overflow>" and _existing_path(root, rel)
        row = {
            "service": service,
            "field": field,
            "repository_path": rel,
            "exists": exists,
            "fail_open_command": fail_open,
        }
        parent_refs.append(row)
        if not exists:
            findings.append(
                {
                    "service": service,
                    "field": field,
                    "repository_path": rel,
                    "reason": (
                        "missing_fail_open_root_relative_source"
                        if fail_open
                        else "missing_root_relative_reference"
                    ),
                }
            )
    if not root_dir:
        for match in ROOT_COMMAND_PATH.finditer(command):
            token = match.group(1).rstrip(".")
            if not _existing_path(root, token):
                findings.append(
                    {
                        "service": service,
                        "field": field,
                        "repository_path": token,
                        "reason": "missing_repo_root_command_reference",
                    }
                )
    for match in ABSOLUTE_RENDER_PATH.finditer(command):
        rel = match.group(1).rstrip(".")
        generated = "/.devtools-browser/" in f"/{rel}"
        anchor = rel.split("/.devtools-browser/", 1)[0] if generated else rel
        exists = _existing_path(root, anchor)
        row = {
            "service": service,
            "field": field,
            "repository_path": rel,
            "anchor_path": anchor,
            "anchor_exists": exists,
            "generated_at_build": generated,
        }
        absolute_refs.append(row)
        if not exists:
            findings.append(
                {
                    "service": service,
                    "field": field,
                    "repository_path": anchor,
                    "reason": "stale_absolute_render_root_coupling",
                }
            )
    return findings, parent_refs, absolute_refs


def audit_render_tree(root: Path, scope: str = "working_tree") -> dict[str, Any]:
    root = root.resolve()
    blueprint = root / "render.yaml"
    if blueprint.is_symlink() or not blueprint.is_file():
        return {
            "scope": scope,
            "status": "FAIL",
            "findings": [
                {"file": "render.yaml", "reason": "missing_or_symlinked_blueprint"}
            ],
        }
    try:
        import yaml
    except ImportError:
        return {
            "scope": scope,
            "status": "UNVERIFIED",
            "reason": "PyYAML unavailable",
            "findings": [],
        }
    try:
        document = yaml.safe_load(blueprint.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        # Do not serialize parser snippets: they can contain source-line values.
        finding = {
            "file": "render.yaml",
            "reason": f"blueprint_parse_error:{type(exc).__name__}",
        }
        mark = getattr(exc, "problem_mark", None)
        if mark is not None:
            finding["line"] = mark.line + 1
        return {"scope": scope, "status": "FAIL", "findings": [finding]}
    if not isinstance(document, dict) or not isinstance(document.get("services"), list):
        return {
            "scope": scope,
            "status": "FAIL",
            "findings": [{"file": "render.yaml", "reason": "services_must_be_a_list"}],
        }
    findings: list[dict[str, Any]] = []
    parent_refs: list[dict[str, Any]] = []
    absolute_refs: list[dict[str, Any]] = []
    services: list[dict[str, Any]] = []
    names: set[str] = set()
    for index, service in enumerate(document["services"]):
        if not isinstance(service, dict) or not isinstance(service.get("name"), str):
            findings.append(
                {"service_index": index, "reason": "invalid_service_record"}
            )
            continue
        name = service["name"]
        if name in names:
            findings.append({"service": name, "reason": "duplicate_service_name"})
        names.add(name)
        root_dir = service.get("rootDir") or ""
        if root_dir and (
            not safe_repo_path(root_dir) or not _existing_path(root, root_dir)
        ):
            findings.append(
                {
                    "service": name,
                    "repository_path": root_dir,
                    "reason": "missing_or_unsafe_rootDir",
                }
            )
        for field in ("dockerfilePath", "dockerContext"):
            value = service.get(field)
            if value is None:
                continue
            if not isinstance(value, str) or (
                value != "."
                and (not safe_repo_path(value) or not _existing_path(root, value))
            ):
                findings.append(
                    {
                        "service": name,
                        "field": field,
                        "repository_path": str(value),
                        "reason": "missing_or_unsafe_deploy_path",
                    }
                )
        for env in service.get("envVars") or []:
            if not isinstance(env, dict) or not isinstance(env.get("key"), str):
                findings.append({"service": name, "reason": "invalid_envVar_record"})
                continue
            key = env["key"]
            value = env.get("value")
            if (
                "value" in env
                and SECRET_NAME.search(key)
                and not key.upper().endswith(LOCATOR_SUFFIXES)
                and (
                    not isinstance(value, str)
                    or not SAFE_VALUE.fullmatch(value.strip())
                )
            ):
                findings.append(
                    {
                        "service": name,
                        "env_key": key,
                        "reason": "secret_named_inline_nonplaceholder",
                    }
                )
            if isinstance(value, str) and "/opt/render/project/src/" in value:
                found, _, absolutes = _command_references(
                    root, name, root_dir, f"envVar:{key}", value
                )
                findings.extend(
                    row
                    for row in found
                    if row["reason"] == "stale_absolute_render_root_coupling"
                )
                absolute_refs.extend(absolutes)
        for field in ("buildCommand", "startCommand", "preDeployCommand"):
            command = service.get(field)
            if isinstance(command, str):
                found, parents, absolutes = _command_references(
                    root, name, root_dir, field, command
                )
                findings.extend(found)
                parent_refs.extend(parents)
                absolute_refs.extend(absolutes)
        services.append(
            {
                "name": name,
                "rootDir": root_dir or None,
                "dockerfilePath": service.get("dockerfilePath"),
                "autoDeploy": service.get("autoDeploy"),
            }
        )
    return {
        "scope": scope,
        "status": "FAIL" if findings else "PASS",
        "services": services,
        "root_relative_references": parent_refs,
        "absolute_root_couplings": absolute_refs,
        "fail_open_copy_reference_count": sum(
            row["fail_open_command"] for row in parent_refs
        ),
        "findings": findings,
        "limitations": [
            "Static path validation is not a Docker build or Render deployment.",
            "Commands local to a service rootDir may create generated directories at build time.",
        ],
    }
