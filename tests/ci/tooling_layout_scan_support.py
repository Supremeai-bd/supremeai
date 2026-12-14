"""Offline filesystem and AST primitives for the #2297 Phase 7 tooling audit.

No repository module is imported or executed. Paths are measured in both their
current and proposed locations so an unapproved proposal never becomes an
implicit move authorization.
"""

from __future__ import annotations

import ast
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

SKIP_DIRS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "build",
        "coverage",
        "dist",
        "node_modules",
        "public-mirror",
        "venv",
    }
)
MAX_TEXT_BYTES = 2_000_000
PATH_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_./-])(?:(?:\.\./|\./)*)((?:scripts|evals|tooling)/"
    r"[A-Za-z0-9_./-]+\.(?:py|sh|json|ya?ml|toml|md|csv))"
)
PARENTS_INDEX = re.compile(
    r"Path\(\s*__file__\s*\)(?:\.resolve\(\))?\.parents\[(\d+)\]"
)
PARENT_CHAIN = re.compile(
    r"Path\(\s*__file__\s*\)(?:\.resolve\(\))?((?:\.parent(?!s))+)"
)


class AuditError(RuntimeError):
    """Operational or unsafe-input failure; never report it as a clean audit."""


@dataclass(frozen=True)
class MoveSpec:
    id: str
    source: str
    destination: str
    surface_id: str | None = None


def inside(path: str, prefix: str) -> bool:
    candidate = PurePosixPath(path)
    parent = PurePosixPath(prefix)
    return candidate == parent or parent in candidate.parents


def is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def spec_for(path: str, specs: Iterable[MoveSpec]) -> MoveSpec | None:
    for spec in specs:
        if inside(path, spec.source) or inside(path, spec.destination):
            return spec
    return None


def canonical_path(path: str, specs: Iterable[MoveSpec]) -> str:
    spec = spec_for(path, specs)
    if spec and inside(path, spec.destination):
        suffix = PurePosixPath(path).relative_to(PurePosixPath(spec.destination))
        return (PurePosixPath(spec.source) / suffix).as_posix()
    return path


def located_path(path: str, spec: MoveSpec, destination: bool) -> str:
    if destination and inside(path, spec.destination):
        return path
    if not destination and inside(path, spec.source):
        return path
    source = PurePosixPath(spec.source if destination else spec.destination)
    target = PurePosixPath(spec.destination if destination else spec.source)
    if not inside(path, source.as_posix()):
        return path
    return (target / PurePosixPath(path).relative_to(source)).as_posix()


def walk_files(root: Path) -> list[Path]:
    if not root.is_dir() or root.is_symlink():
        raise AuditError(f"audit root must be a real directory: {root}")
    found: list[Path] = []
    for directory, dirnames, filenames in os.walk(root):
        base = Path(directory)
        dirnames[:] = sorted(name for name in dirnames if name not in SKIP_DIRS)
        for name in dirnames:
            if (base / name).is_symlink():
                raise AuditError(f"symlinked directory refused: {base / name}")
        for name in sorted(filenames):
            if name == ".git":
                continue
            path = base / name
            if path.is_symlink():
                raise AuditError(f"symlinked file refused: {path}")
            found.append(path)
    return sorted(found, key=lambda path: path.relative_to(root).as_posix())


def read_text_index(
    root: Path, files: Iterable[Path]
) -> tuple[dict[str, str], list[str]]:
    texts: dict[str, str] = {}
    skipped: list[str] = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            if path.stat().st_size > MAX_TEXT_BYTES:
                skipped.append(rel)
                continue
            raw = path.read_bytes()
            if b"\x00" in raw:
                skipped.append(rel)
                continue
            texts[rel] = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            skipped.append(rel)
    return texts, skipped


def _is_main_guard(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "__name__"
        and any(
            isinstance(item, ast.Constant) and item.value == "__main__"
            for item in node.test.comparators
        )
    )


def _ancestor_records(
    root: Path, rel: str, text: str, spec: MoveSpec
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), 1):
        expressions = [
            (match.group(0), int(match.group(1)) + 1)
            for match in PARENTS_INDEX.finditer(line)
        ]
        expressions.extend(
            (match.group(0), match.group(1).count(".parent"))
            for match in PARENT_CHAIN.finditer(line)
        )
        if "__file__" in line and "dirname(" in line:
            expressions.append((line.strip(), line.count("dirname(")))
        moved_rel = located_path(rel, spec, destination=True)
        for expression, levels in expressions:
            if levels < 1:
                continue
            records.append(
                _ancestor_record(root, rel, moved_rel, spec, number, expression, levels)
            )
    return records


def _ascend(path: Path, levels: int) -> Path | None:
    try:
        return path.parents[levels - 1]
    except IndexError:
        return None


def _semantic_base(base: Path | None, root: Path, source: Path) -> tuple[str, str]:
    if base is None:
        return ("filesystem_overflow", "")
    if base == root:
        return ("repo_root", ".")
    if is_within(base, source):
        return ("tooling_internal", base.relative_to(source).as_posix())
    return ("other", os.path.relpath(base, root))


def _ancestor_record(
    root: Path,
    rel: str,
    moved_rel: str,
    spec: MoveSpec,
    line: int,
    expression: str,
    levels: int,
) -> dict[str, Any]:
    base = _ascend((root / rel).resolve(), levels)
    moved_base = _ascend((root / moved_rel).resolve(), levels)
    kind, detail = _semantic_base(base, root, (root / spec.source).resolve())
    if kind == "repo_root":
        expected = root.resolve()
    elif kind == "tooling_internal":
        expected = (root / spec.destination / detail).resolve()
    else:
        expected = base
    stable = moved_base == expected
    return {
        "path": rel,
        "line": line,
        "expression": expression,
        "levels": levels,
        "base_kind": kind,
        "base_detail": detail,
        "moved_base": (
            os.path.relpath(moved_base, root)
            if moved_base is not None
            else "<overflow>"
        ),
        "stable": stable,
    }


def _module_name(rel: str) -> str:
    parts = list(PurePosixPath(rel).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _module_index(files: Iterable[Path], root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in files:
        if path.suffix != ".py":
            continue
        rel = path.relative_to(root).as_posix()
        if rel.startswith(("scripts/", "tooling/", "evals/")):
            name = _module_name(rel)
            if name:
                result[name] = rel
    return result


def _relative_module(rel: str, module: str, level: int) -> str:
    parts = list(PurePosixPath(rel).parent.parts)
    if level > 1:
        parts = parts[: -(level - 1)]
    if module:
        parts.extend(module.split("."))
    return ".".join(parts)


def _resolve_sibling(root: Path, path: Path, module: str) -> str | None:
    if not module:
        return None
    target = path.parent.joinpath(*module.split("."))
    for candidate in (target.with_suffix(".py"), target / "__init__.py"):
        if candidate.is_file():
            return candidate.relative_to(root).as_posix()
    return None


def _resolve_module(
    root: Path, path: Path, module: str, modules: dict[str, str]
) -> str | None:
    target = modules.get(module)
    if target is None and not module.startswith(("scripts.", "tooling.", "evals.")):
        target = _resolve_sibling(root, path, module)
    return target


def _from_candidates(node: ast.ImportFrom, rel: str) -> tuple[str, list[str]]:
    base = node.module or ""
    if node.level:
        base = _relative_module(rel, base, node.level)
    aliases = [
        f"{base}.{alias.name}" for alias in node.names if base and alias.name != "*"
    ]
    return base, aliases


def _import_targets(
    tree: ast.Module,
    root: Path,
    path: Path,
    rel: str,
    modules: dict[str, str],
) -> tuple[list[tuple[int, str, str | None]], list[tuple[int, str]]]:
    resolved: list[tuple[int, str, str | None]] = []
    dynamic: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base, aliases = _from_candidates(node, rel)
            if any(_resolve_module(root, path, name, modules) for name in aliases):
                names = aliases
            elif base:
                names = [base]
        elif (
            isinstance(node, ast.Call)
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            func = ast.unparse(node.func)
            if func.endswith("import_module") or func == "__import__":
                dynamic.append((node.lineno, node.args[0].value))
        for module in names:
            target = _resolve_module(root, path, module, modules)
            if target is not None or module.startswith(("scripts.", "tooling.")):
                resolved.append((node.lineno, module, target))
    return resolved, dynamic


def scan_python(
    root: Path, files: list[Path], specs: tuple[MoveSpec, ...]
) -> dict[str, Any]:
    modules = _module_index(files, root)
    records: dict[str, dict[str, Any]] = {spec.id: {} for spec in specs}
    imports: list[dict[str, Any]] = []
    dynamic: list[dict[str, Any]] = []
    edges: dict[str, set[str]] = {}
    entrypoints: list[str] = []
    parse_errors: list[dict[str, str]] = []
    namespaces = tuple(
        root_path.replace("/", ".")
        for spec in specs
        for root_path in (spec.source, spec.destination)
    )

    def tracked_namespace(module: str) -> bool:
        return any(
            module == prefix or module.startswith(prefix + ".") for prefix in namespaces
        )

    for path in files:
        rel = path.relative_to(root).as_posix()
        spec = spec_for(rel, specs)
        canonical = canonical_path(rel, specs)
        mode = path.stat().st_mode
        shebang = False
        try:
            with path.open("rb") as stream:
                shebang = stream.read(2) == b"#!"
        except OSError:
            pass
        is_entrypoint = False
        ancestors: list[dict[str, Any]] = []
        tree: ast.Module | None = None
        text = ""
        if path.suffix == ".py":
            try:
                text = path.read_text(encoding="utf-8")
                tree = ast.parse(text, filename=rel)
            except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as exc:
                parse_errors.append(
                    {"path": rel, "error": f"{type(exc).__name__}: {exc}"}
                )
                continue
            is_entrypoint = any(_is_main_guard(node) for node in ast.walk(tree))
            if is_entrypoint and rel.startswith(("scripts/", "evals/", "tooling/")):
                entrypoints.append(rel)
            if spec:
                ancestors = _ancestor_records(root, rel, text, spec)
        if spec and inside(canonical, spec.source):
            records[spec.id][canonical] = {
                "actual_path": rel,
                "entrypoint": is_entrypoint,
                "shebang": shebang,
                "executable": bool(mode & stat.S_IXUSR),
                "ancestors": ancestors,
            }
        if tree is None:
            continue
        resolved, dynamic_calls = _import_targets(tree, root, path, rel, modules)
        edges[canonical] = set()
        for line, module, target in resolved:
            if target:
                edges[canonical].add(canonical_path(target, specs))
            target_spec = spec_for(target or module.replace(".", "/"), specs)
            if tracked_namespace(module) and target_spec:
                imports.append(
                    {
                        "caller": rel,
                        "line": line,
                        "module": module,
                        "mapping": target_spec.id,
                        "target": canonical_path(target, specs) if target else None,
                        "resolved": target is not None,
                        "external": spec is None or spec.id != target_spec.id,
                    }
                )
        for line, module in dynamic_calls:
            if tracked_namespace(module):
                target = modules.get(module)
                dynamic.append(
                    {
                        "caller": rel,
                        "line": line,
                        "module": module,
                        "resolved": target is not None,
                        "target": canonical_path(target, specs) if target else None,
                    }
                )
    return {
        "records": records,
        "imports": imports,
        "dynamic_imports": dynamic,
        "edges": edges,
        "entrypoints": entrypoints,
        "parse_errors": parse_errors,
    }


def literal_callers(
    texts: dict[str, str], files: list[Path], root: Path, specs: tuple[MoveSpec, ...]
) -> dict[str, list[dict[str, Any]]]:
    aliases: dict[str, tuple[str, str, str]] = {}
    for path in files:
        rel = path.relative_to(root).as_posix()
        spec = spec_for(rel, specs)
        if spec:
            canonical = canonical_path(rel, specs)
            aliases[rel] = (
                spec.id,
                "destination" if inside(rel, spec.destination) else "source",
                canonical,
            )
            aliases[located_path(canonical, spec, destination=True)] = (
                spec.id,
                "destination",
                canonical,
            )
            aliases[canonical] = (spec.id, "source", canonical)
    uncommon_aliases = sorted(
        (
            alias
            for alias in aliases
            if PurePosixPath(alias).suffix.lower()
            not in {".py", ".sh", ".json", ".yml", ".yaml", ".toml", ".md", ".csv"}
        ),
        key=len,
        reverse=True,
    )
    uncommon_pattern = (
        re.compile(
            r"(?<![A-Za-z0-9_./-])("
            + "|".join(re.escape(alias) for alias in uncommon_aliases)
            + r")(?![A-Za-z0-9_./-])"
        )
        if uncommon_aliases
        else None
    )
    callers: dict[str, list[dict[str, Any]]] = {}
    for rel, text in texts.items():
        seen: set[tuple[str, str]] = set()
        matches = list(PATH_TOKEN.finditer(text))
        if uncommon_pattern:
            matches.extend(uncommon_pattern.finditer(text))
        for match in sorted(matches, key=lambda item: item.start()):
            token = match.group(1)
            alias = aliases.get(token)
            if alias is None or (rel, token) in seen:
                continue
            seen.add((rel, token))
            mapping, form, canonical = alias
            if rel == token:
                continue
            callers.setdefault(canonical, []).append(
                {
                    "caller": rel,
                    "line": text.count("\n", 0, match.start()) + 1,
                    "referenced_path": token,
                    "form": form,
                    "mapping": mapping,
                }
            )
    return {
        key: sorted(value, key=lambda row: (row["caller"], row["line"]))
        for key, value in callers.items()
    }


def authority_closure(
    edges: dict[str, set[str]], seeds: Iterable[str]
) -> dict[str, Any]:
    pending = list(seeds)
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        pending.extend(sorted(edges.get(current, set()) - seen))
    return {
        "seeds": sorted(seeds),
        "missing_seeds": sorted(seed for seed in seeds if seed not in edges),
        "reachable_files": sorted(seen),
        "reachable_file_count": len(seen),
    }
