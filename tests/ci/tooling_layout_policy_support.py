"""Policy, scanner-coverage and non-secret example probes for the Phase 7 audit."""

from __future__ import annotations

import ast
import copy
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from tooling_layout_scan_support import MoveSpec, inside, located_path, spec_for

CONFIG_EXAMPLES = (
    ".env.example",
    ".env.grafana.example",
    ".env.production.example",
    "gateway/env-templates/gateway.env.template",
    "infrastructure/mcp-control-plane/mcp_config.remote.json",
)
PLACEHOLDER_VALUE = re.compile(
    r"^(?:$|<[^>]+>|\$\{[^}]+\}|\$\([^)]+\)|\{\{.*\}\}|"
    r"__VAULT:[A-Z0-9_./:-]+|"
    r"(?i:your[_-].*|change[_-]?me.*|replace[_-].*|example.*|dummy.*|"
    r"placeholder.*|xxx+|none|null|true|false|\d+)|"
    r"[A-Z][A-Z_]*_[A-Z_]+_[A-Z_]+)$"
)
SECRET_NAME = re.compile(
    r"(?i)(secret|token|password|passwd|api[_-]?key|private[_-]?key|"
    r"client[_-]?secret|access[_-]?key|credential)"
)
POLICY_FILES = (
    "scripts/ci/bandit_sast_guard.py",
    "scripts/ci/boundary_sanitization_guard.py",
    "scripts/ci/run_guards.py",
    "scripts/ci/architecture_gap_guardian.py",
    "scripts/ci/module_layout_guard.py",
    "scripts/ci/generate_module_capability_matrix.py",
    "scripts/ci/env_registry.json",
)


def active_rel(root: Path, rel: str, specs: tuple[MoveSpec, ...]) -> str | None:
    if (root / rel).is_file():
        return rel
    spec = spec_for(rel, specs)
    if spec:
        moved = located_path(rel, spec, destination=True)
        if (root / moved).is_file():
            return moved
    return None


def literal_assignment(root: Path, rel: str, name: str, default: Any) -> Any:
    path = root / rel
    if not path.is_file():
        return default
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in tree.body:
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            else:
                targets = []
            if any(
                isinstance(target, ast.Name) and target.id == name for target in targets
            ):
                return ast.literal_eval(node.value)
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
        return default
    return default


def regex_assignment(root: Path, rel: str, name: str) -> str:
    path = root / rel
    if not path.is_file():
        return ""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name) and target.id == name
                    for target in node.targets
                )
                and isinstance(node.value, ast.Call)
                and node.value.args
            ):
                return str(ast.literal_eval(node.value.args[0]))
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
        return ""
    return ""


def _root_collections(root: Path, rel: str) -> dict[str, Any]:
    path = root / rel
    result: dict[str, Any] = {}
    if not path.is_file():
        return result
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in tree.body:
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                if not isinstance(target, ast.Name) or not target.id.isupper():
                    continue
                try:
                    value = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    continue
                encoded = repr(value)
                if len(encoded) < 2500 and ("scripts" in encoded or "core" in encoded):
                    result[target.id] = value
    except (OSError, UnicodeDecodeError, SyntaxError):
        return {}
    return result


def _watch_covers(watch: str, prefix: str) -> bool:
    normalized = watch.strip().rstrip("/")
    if normalized in {"", ".", "./"}:
        return True
    return inside(prefix, normalized) or inside(normalized, prefix)


def prefix_count(text: str, prefix: str) -> int:
    pattern = re.compile(
        r"(?<![A-Za-z0-9_./-])(?:(?:\.\./|\./)*)" + re.escape(prefix.rstrip("/")) + r"/"
    )
    return sum(1 for _ in pattern.finditer(text))


def _env_registry_counts(
    root: Path, spec: MoveSpec, specs: tuple[MoveSpec, ...]
) -> dict[str, int]:
    rel = active_rel(root, "scripts/ci/env_registry.json", specs)
    path = root / rel if rel else root / "__missing_env_registry__"
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"source": 0, "destination": 0, "variables": 0}
    counts = Counter()
    for row in registry.values():
        if not isinstance(row, dict):
            continue
        counts["variables"] += 1
        files = row.get("files", [])
        if any(isinstance(item, str) and inside(item, spec.source) for item in files):
            counts["source"] += 1
        if any(
            isinstance(item, str) and inside(item, spec.destination) for item in files
        ):
            counts["destination"] += 1
    return dict(counts)


def scanner_coverage(
    root: Path,
    texts: dict[str, str],
    spec: MoveSpec,
    specs: tuple[MoveSpec, ...],
    policy: dict[str, str | None],
) -> dict[str, Any]:
    def location(rel: str) -> str:
        return policy[rel] or "__missing_policy__.py"

    bandit_rel = location("scripts/ci/bandit_sast_guard.py")
    targets = literal_assignment(root, bandit_rel, "SCAN_TARGETS", ())
    enforced = literal_assignment(root, bandit_rel, "ENFORCED_PREFIXES", ())
    boundary = literal_assignment(
        root,
        location("scripts/ci/boundary_sanitization_guard.py"),
        "APPROVED_TOP_LEVEL_DIRS",
        set(),
    )
    run_guards_rel = location("scripts/ci/run_guards.py")
    watches = literal_assignment(root, run_guards_rel, "WATCH_PATHS", {})
    always_run = set(literal_assignment(root, run_guards_rel, "ALWAYS_RUN", set()))
    pattern = regex_assignment(
        root,
        location("scripts/ci/architecture_gap_guardian.py"),
        "_PY_PATH_TOKEN_RE",
    )
    source_watchers = {
        name
        for name, prefixes in watches.items()
        if any(_watch_covers(item, spec.source) for item in prefixes)
    }
    destination_watchers = {
        name
        for name, prefixes in watches.items()
        if any(_watch_covers(item, spec.destination) for item in prefixes)
    }
    workflows = {
        rel: text for rel, text in texts.items() if rel.startswith(".github/workflows/")
    }
    source_top = spec.source.split("/", 1)[0]
    top = spec.destination.split("/", 1)[0]
    return {
        "boundary_source_approved": source_top in boundary,
        "boundary_destination_approved": top in boundary,
        "bandit_source_scanned": source_top in targets,
        "bandit_source_fail_closed": any(
            spec.source.startswith(prefix) for prefix in enforced
        ),
        "bandit_destination_scanned": top in targets,
        "bandit_destination_fail_closed": any(
            spec.destination.startswith(prefix) for prefix in enforced
        ),
        "bandit_enforced_prefixes": sorted(enforced),
        "architecture_path_regex_matches_destination": bool(
            pattern and re.search(pattern, f"{spec.destination}/probe.py")
        ),
        "source_guard_watchers": len(source_watchers),
        "destination_guard_watchers": len(destination_watchers),
        "non_always_run_watchers_missing_destination": sorted(
            source_watchers - destination_watchers - always_run
        ),
        "workflow_source_occurrences": sum(
            prefix_count(text, spec.source) for text in workflows.values()
        ),
        "workflow_destination_occurrences": sum(
            prefix_count(text, spec.destination) for text in workflows.values()
        ),
        "env_registry_variables": _env_registry_counts(root, spec, specs),
        "layout_policy_collections": {
            rel: _root_collections(root, location(rel))
            for rel in (
                "scripts/ci/module_layout_guard.py",
                "scripts/ci/generate_module_capability_matrix.py",
            )
        },
    }


def config_example_audit(root: Path, files: list[Path]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []

    def inspect_value(rel: str, name: str, value: str, line: int | None) -> str:
        value = value.strip().strip("\"'")
        if PLACEHOLDER_VALUE.fullmatch(value):
            return "placeholder_or_empty"
        if SECRET_NAME.search(name):
            finding = {
                "file": rel,
                "name": name,
                "reason": "secret_named_nonplaceholder",
            }
            if line is not None:
                finding["line"] = line
            findings.append(finding)
            return "secret_named_nonplaceholder"
        return "non_secret_literal"

    for rel in CONFIG_EXAMPLES:
        path = root / rel
        if not path.is_file():
            continue
        counts: Counter[str] = Counter()
        if path.suffix == ".json":
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                findings.append(
                    {"file": rel, "reason": f"unreadable:{type(exc).__name__}"}
                )
                continue

            def visit(
                value: Any,
                name: str = "",
                *,
                rel: str = rel,
                counts: Counter[str] = counts,
            ) -> None:
                if isinstance(value, dict):
                    for key, child in value.items():
                        visit(child, f"{name}.{key}" if name else str(key))
                elif isinstance(value, list):
                    for index, child in enumerate(value):
                        visit(child, f"{name}[{index}]")
                elif isinstance(value, str):
                    counts[inspect_value(rel, name, value, None)] += 1

            visit(document)
        else:
            for line_number, raw in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1
            ):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                if "=" not in line:
                    counts["non_assignment"] += 1
                    continue
                name, value = line.split("=", 1)
                counts["assignments"] += 1
                counts[inspect_value(rel, name.strip(), value, line_number)] += 1
        rows.append({"file": rel, "counts": dict(counts)})
    unexpected_env_files = [
        path.relative_to(root).as_posix()
        for path in files
        if path.name.startswith(".env")
        and not path.name.endswith((".example", ".template"))
    ]
    for rel in unexpected_env_files:
        findings.append({"file": rel, "reason": "unexpected_non_example_env_file"})
    return {
        "policy": "metadata_only_values_never_emitted",
        "files": rows,
        "unexpected_non_example_env_files": unexpected_env_files,
        "findings": findings,
    }


def compact_report(report: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(report)
    for mapping in result["mappings"]:
        for row in mapping["entrypoints"]:
            row.pop("literal_callers", None)
    return result
