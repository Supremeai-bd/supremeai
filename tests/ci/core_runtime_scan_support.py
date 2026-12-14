"""AST/import primitives for the #2297 Core runtime relocation audit.

No application module is executed and ``sys.path`` is never changed. The
scanner keeps host folders (``services/``) separate from Python's canonical
``core`` namespace and measures the legacy flat-import mode explicitly.
"""

from __future__ import annotations

import ast
import collections
import os
import re
from importlib.machinery import PathFinder
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

IMPORT_NAMESPACE = "core"
SKIP_DIRS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".next",
        ".pytest_cache",
        ".ruff_cache",
        ".turbo",
        ".venv",
        "__pycache__",
        "build",
        "coverage",
        "dist",
        "htmlcov",
        "node_modules",
        "public-mirror",
        "venv",
    }
)
PARENTS_INDEX = re.compile(r"\.parents\[(\d+)\]")


def rel_path(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def inside_core(rel: str, core_dir: str) -> bool:
    path = PurePosixPath(rel)
    core = PurePosixPath(core_dir)
    return path == core or core in path.parents


def is_production_core(rel: str, core_dir: str) -> bool:
    if not inside_core(rel, core_dir):
        return False
    inner = PurePosixPath(rel).relative_to(PurePosixPath(core_dir))
    return "tests" not in inner.parts and inner.name != "conftest.py"


def is_test_path(rel: str) -> bool:
    path = PurePosixPath(rel)
    return (
        "tests" in path.parts
        or path.name == "conftest.py"
        or path.name.startswith("test_")
        or path.name.endswith("_test.py")
    )


def area_of(rel: str, core_dir: str) -> str:
    if inside_core(rel, core_dir):
        return "core"
    parts = PurePosixPath(rel).parts
    return parts[0] if len(parts) > 1 else "<root>"


def import_roots(root: Path, core_dir: str = "core") -> tuple[Path, Path]:
    """Return ``(package_parent, flat_core_root)`` for the two import modes."""
    core_path = (root / core_dir).resolve()
    return core_path.parent, core_path


def local_spec(fullname: str, search_roots: Iterable[Path]) -> Any:
    """Resolve exactly as one ordered path list, including PEP 420 precedence."""
    parts = fullname.split(".")
    search_path = [str(path) for path in search_roots]
    spec = None
    for index in range(len(parts)):
        # Pass only this segment: dotted names make PathFinder consult an
        # already-imported parent in sys.modules, which this offline probe
        # deliberately neither requires nor populates.
        spec = PathFinder.find_spec(parts[index], search_path)
        if spec is None:
            return None
        if index < len(parts) - 1:
            locations = spec.submodule_search_locations
            if locations is None:
                return None
            search_path = list(locations)
    return spec


def _core_modules(core_path: Path) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {
        "namespaced": set(),
        "flat": set(),
        "ns_packages": set(),
        "bare_packages": set(),
    }
    for directory, dirnames, filenames in os.walk(core_path):
        dirnames[:] = sorted(name for name in dirnames if name not in SKIP_DIRS)
        base = Path(directory)
        dotted = ".".join(base.relative_to(core_path).parts)
        ns_package = f"core.{dotted}" if dotted else "core"
        result["ns_packages"].add(ns_package)
        if dotted:
            result["bare_packages"].add(dotted)
        if "__init__.py" in filenames:
            result["namespaced"].add(ns_package)
            if dotted:
                result["flat"].add(dotted)
        for filename in filenames:
            if not filename.endswith(".py") or filename == "__init__.py":
                continue
            stem = filename[:-3]
            result["namespaced"].add(f"{ns_package}.{stem}")
            result["flat"].add(f"{dotted}.{stem}" if dotted else stem)
    return result


def _repo_modules(
    root: Path, core_path: Path, python_files: Iterable[Path]
) -> dict[str, set[str]]:
    modules: set[str] = set()
    packages: set[str] = set()
    top_dirs = {
        path.name
        for path in root.iterdir()
        if path.is_dir() and path.name not in SKIP_DIRS and path.resolve() != core_path
    }
    for path in python_files:
        if is_within(path, core_path):
            continue
        parts = list(path.relative_to(root).parts)
        if not parts or parts[0].startswith("."):
            continue
        parts[-1] = parts[-1][:-3]
        if parts[-1] == "__init__":
            parts.pop()
        if parts:
            modules.add(".".join(parts))
            for index in range(1, len(parts)):
                packages.add(".".join(parts[:index]))
        for index in range(1, len(path.relative_to(root).parts)):
            packages.add(".".join(path.relative_to(root).parts[:index]))
    return {"modules": modules, "packages": packages, "top_dirs": top_dirs}


def build_index(
    root: Path, core_path: Path, python_files: list[Path]
) -> dict[str, Any]:
    core = _core_modules(core_path)
    repo = _repo_modules(root, core_path, python_files)
    bare_roots = {
        name.split(".", 1)[0] for name in core["flat"] | core["bare_packages"] if name
    }
    return {
        **core,
        **repo,
        "bare_roots": bare_roots,
        "search_roots": (core_path.parent, core_path),
        "core_path": core_path,
        "layout_collisions": sorted(bare_roots & repo["top_dirs"]),
    }


def _func_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parts: list[str] = []
        current: ast.AST = node
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if isinstance(current, ast.Name):
            parts.append(current.id)
        return ".".join(reversed(parts))
    return ""


def _has_dunder_file(node: ast.AST) -> bool:
    return any(
        isinstance(item, ast.Name) and item.id == "__file__" for item in ast.walk(node)
    )


def _parent_chain_depth(node: ast.AST) -> int | None:
    if not isinstance(node, ast.Attribute) or node.attr != "parent":
        return None
    depth = 0
    current: ast.AST = node
    while isinstance(current, ast.Attribute) and current.attr == "parent":
        depth += 1
        current = current.value
    if isinstance(current, ast.Call) and _func_name(current.func).endswith("resolve"):
        current = (
            current.func.value if isinstance(current.func, ast.Attribute) else current
        )
    return depth if _has_dunder_file(current) else None


def _dirname_depth(node: ast.AST) -> int | None:
    names = {"dirname", "os.path.dirname"}
    if (
        not isinstance(node, ast.Call)
        or _func_name(node.func) not in names
        or not node.args
    ):
        return None
    depth = 0
    current: ast.AST = node
    while (
        isinstance(current, ast.Call)
        and _func_name(current.func) in names
        and current.args
    ):
        depth += 1
        current = current.args[0]
    wrappers = {"abspath", "realpath", "os.path.abspath", "os.path.realpath"}
    while (
        isinstance(current, ast.Call)
        and _func_name(current.func) in wrappers
        and current.args
    ):
        current = current.args[0]
    return depth if isinstance(current, ast.Name) and current.id == "__file__" else None


def _ancestor_record(
    path: Path,
    root: Path,
    core_path: Path,
    core_dir: str,
    node: ast.AST,
    parent_count: int,
) -> dict[str, Any]:
    try:
        base = path.resolve().parents[parent_count - 1]
        display = os.path.relpath(base, root)
        internal = is_within(base, core_path.resolve())
        index_error = False
    except (IndexError, OSError):
        base = None
        display = "<above-filesystem-root>"
        internal = False
        index_error = True
    if internal:
        target = "core_internal"
    elif base == root:
        target = "repo_root"
    elif base is not None and is_within(base, root):
        target = "repo_subdirectory"
    else:
        target = "outside_repo_root"
    return {
        "path": rel_path(path, root),
        "line": node.lineno,
        "expression": ast.unparse(node),
        "parent_count": parent_count,
        "resolved_base": display,
        "classification": "core_internal" if internal else "repo_or_external_ancestor",
        "current_target": target,
        "production": is_production_core(rel_path(path, root), core_dir),
        "index_error": index_error,
    }


def ancestor_references(
    tree: ast.Module, path: Path, root: Path, core_path: Path, core_dir: str
) -> list[dict[str, Any]]:
    found: dict[tuple[int, int], dict[str, Any]] = {}
    nested: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "parent"
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "parent"
        ):
            nested.add(id(node.value))
        if (
            isinstance(node, ast.Call)
            and _func_name(node.func) in {"dirname", "os.path.dirname"}
            and node.args
            and isinstance(node.args[0], ast.Call)
            and _func_name(node.args[0].func) in {"dirname", "os.path.dirname"}
        ):
            nested.add(id(node.args[0]))
    for node in ast.walk(tree):
        if id(node) in nested:
            continue
        depth: int | None = None
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "parents"
            and _has_dunder_file(node)
        ):
            match = PARENTS_INDEX.search(ast.unparse(node))
            if match:
                depth = int(match.group(1)) + 1
        if depth is None:
            depth = _parent_chain_depth(node)
        if depth is None:
            depth = _dirname_depth(node)
        if depth is None:
            continue
        key = (node.lineno, node.col_offset)
        previous = found.get(key)
        if previous is None or previous["parent_count"] < depth:
            found[key] = _ancestor_record(path, root, core_path, core_dir, node, depth)
    return sorted(found.values(), key=lambda item: (item["path"], item["line"]))


def _new_state() -> dict[str, Any]:
    return {
        "counts": collections.Counter(),
        "bare_roots": collections.Counter(),
        "external": collections.Counter(),
        "external_tests": collections.Counter(),
        "dunder_files": set(),
        "dynamic": [],
        "alias_files": set(),
        "alias_operations": 0,
        "path_bridges": [],
        "ancestors": [],
        "cross_tree": [],
        "unresolved": [],
        "parse_errors": [],
    }


def _spec_touches_outside(spec: Any, core_path: Path) -> bool:
    if spec is None:
        return False
    locations = list(spec.submodule_search_locations or ())
    if spec.origin and spec.origin not in {"built-in", "frozen", "namespace"}:
        locations.append(spec.origin)
    return any(not is_within(Path(item).resolve(), core_path) for item in locations)


def _record_import(
    module_name: str,
    node: ast.AST,
    rel: str,
    in_core: bool,
    production: bool,
    index: dict[str, Any],
    state: dict[str, Any],
) -> None:
    if module_name == "core" or module_name.startswith("core."):
        state["counts"]["namespaced"] += 1
        if production:
            state["counts"]["namespaced_production_core"] += 1
        if not in_core:
            counter = (
                state["external_tests"] if is_test_path(rel) else state["external"]
            )
            counter[area_of(rel, index["core_dir"])] += 1
        if (
            module_name not in index["namespaced"]
            and module_name not in index["ns_packages"]
            and not is_test_path(rel)
        ):
            state["unresolved"].append(
                {
                    "path": rel,
                    "line": node.lineno,
                    "module": module_name,
                    "mode": "core",
                }
            )
        return
    root_name = module_name.split(".", 1)[0]
    if not in_core or root_name not in index["bare_roots"]:
        return
    state["counts"]["bare" if production else "bare_tests"] += 1
    if not production:
        return
    state["bare_roots"][root_name] += 1
    flat_ok = module_name in index["flat"] or module_name in index["bare_packages"]
    repo_ok = module_name in index["modules"] or module_name in index["packages"]
    # Resolve the ordered dual-root mode rather than treating every same-named
    # host folder as a provider. A repo package can also shadow Core while
    # lacking the requested child (for example ``skills.skill_registry``).
    top_spec = local_spec(root_name, index["search_roots"])
    resolved = local_spec(module_name, index["search_roots"])
    if (
        _spec_touches_outside(top_spec, index["core_path"])
        or _spec_touches_outside(resolved, index["core_path"])
        or (repo_ok and not flat_ok)
    ):
        state["cross_tree"].append(
            {
                "path": rel,
                "line": node.lineno,
                "module": module_name,
                "flat_core_candidate": flat_ok,
                "repo_root_candidate": repo_ok,
            }
        )
    if not flat_ok and not repo_ok:
        state["unresolved"].append(
            {
                "path": rel,
                "line": node.lineno,
                "module": module_name,
                "mode": "flat_or_repo",
            }
        )


def _scan_file(
    path: Path,
    root: Path,
    core_path: Path,
    index: dict[str, Any],
    state: dict[str, Any],
) -> None:
    rel = rel_path(path, root)
    core_dir = index["core_dir"]
    in_core = inside_core(rel, core_dir)
    production = is_production_core(rel, core_dir)
    try:
        tree = ast.parse(path.read_bytes(), filename=rel)
    except (OSError, SyntaxError, ValueError) as exc:
        state["parse_errors"].append(
            {"path": rel, "error": f"{type(exc).__name__}: {exc}"}
        )
        return
    if in_core:
        state["counts"]["production_py" if production else "test_py"] += 1
        state["ancestors"].extend(
            ancestor_references(tree, path, root, core_path, core_dir)
        )
        if production and _has_dunder_file(tree):
            state["dunder_files"].add(rel)
    for node in ast.walk(tree):
        imported: list[str] = []
        if isinstance(node, ast.Import):
            imported = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level and production:
                state["counts"]["relative"] += 1
            elif not node.level and node.module:
                imported = [node.module]
        for module_name in imported:
            _record_import(module_name, node, rel, in_core, production, index, state)
        if not (in_core and production and isinstance(node, ast.Call)):
            continue
        function_name = _func_name(node.func)
        if function_name == "__import__" or function_name.endswith(
            (".import_module", ".spec_from_file_location")
        ):
            state["dynamic"].append(
                {
                    "path": rel,
                    "line": node.lineno,
                    "call": function_name,
                    "argument": ast.unparse(node.args[0])[:180] if node.args else "",
                }
            )
        if isinstance(node.func, ast.Attribute) and node.func.attr in {
            "append",
            "extend",
            "insert",
            "setdefault",
        }:
            target = ast.unparse(node.func.value)
            if target in {"sys.modules", "_sys.modules"}:
                state["alias_operations"] += 1
                state["alias_files"].add(rel)
            elif target == "__path__":
                state["path_bridges"].append(
                    {"path": rel, "line": node.lineno, "operation": node.func.attr}
                )


def scan_python_files(
    root: Path, core_dir: str, python_files: list[Path]
) -> dict[str, Any]:
    core_path = (root / core_dir).resolve()
    index = build_index(root, core_path, python_files)
    index["core_dir"] = core_dir
    state = _new_state()
    for path in python_files:
        _scan_file(path, root, core_path, index, state)
    counts = state["counts"]
    production_ancestors = [item for item in state["ancestors"] if item["production"]]
    external = [
        item
        for item in production_ancestors
        if item["classification"] != "core_internal"
    ]
    test_external = [
        item
        for item in state["ancestors"]
        if not item["production"] and item["classification"] != "core_internal"
    ]
    return {
        "core_production_py": counts["production_py"],
        "core_test_py": counts["test_py"],
        "imports": {
            "namespaced_core_imports_all": counts["namespaced"],
            "namespaced_core_imports_production_core": counts[
                "namespaced_production_core"
            ],
            "core_bare_imports_production": counts["bare"],
            "core_bare_imports_tests": counts["bare_tests"],
            "core_bare_roots_production": dict(sorted(state["bare_roots"].items())),
            "core_bare_unique_roots_production": len(state["bare_roots"]),
            "core_relative_imports_production": counts["relative"],
            "external_namespaced_imports_by_area": dict(
                sorted(state["external"].items())
            ),
            "external_namespaced_test_imports_by_area": dict(
                sorted(state["external_tests"].items())
            ),
            "cross_tree_or_shadowed_bare_imports_production": len(state["cross_tree"]),
            "cross_tree_or_shadowed_bare_import_details": state["cross_tree"],
            "layout_root_collisions": index["layout_collisions"],
            "unresolved_static_core_imports": state["unresolved"],
        },
        "path_coupling": {
            "production_dunder_file_files": len(state["dunder_files"]),
            "production_ancestor_references": len(production_ancestors),
            "production_core_internal_ancestor_references": len(production_ancestors)
            - len(external),
            "production_external_ancestor_references": len(external),
            "production_external_ancestor_files": len(
                {item["path"] for item in external}
            ),
            "production_repo_root_ancestor_references": sum(
                item["current_target"] == "repo_root" for item in external
            ),
            "production_outside_repo_ancestor_references": sum(
                item["current_target"] == "outside_repo_root" for item in external
            ),
            "test_external_ancestor_references": len(test_external),
            "external_ancestor_details": external,
            "dynamic_import_calls_production": len(state["dynamic"]),
            "dynamic_import_files_production": len(
                {item["path"] for item in state["dynamic"]}
            ),
            "dynamic_import_details": state["dynamic"],
            "sys_modules_alias_operations": state["alias_operations"],
            "sys_modules_alias_files": len(state["alias_files"]),
            "path_extension_bridges": state["path_bridges"],
        },
        "parse_errors": state["parse_errors"],
    }
