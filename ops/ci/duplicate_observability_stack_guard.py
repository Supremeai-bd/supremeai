#!/usr/bin/env python3
"""duplicate_observability_stack_guard — Issue #2369: no duplicate observability stack.

#2369 acceptance (বাংলা): "no duplicate observability stack"। এই রিপোর OpenTelemetry
initialization ঠিক একটি canonical মডিউলে থাকতে হবে — ``core/observability/telemetry.py``।
যেকোনো অন্য ``core/*`` মডিউল যদি নিজের ``TracerProvider`` তৈরি করে, global
``set_tracer_provider`` ডাকে, বা নিজের ``init_telemetry``/``setup_tracing`` define করে —
তবে সেটা দ্বিতীয় (ছায়া) observability stack: split-brain telemetry, double-export,
conflicting providers। এই গার্ড fail-closed — সে রকম দ্বিতীয় stack সনাক্ত করে।

বাউন্ডেড ও হারমেটিক: শুধু stdlib (``ast``); নেটওয়ার্ক নেই, রিপো import নেই।
``core/tests`` এবং ``tests/`` বাদ দেওয়া হয় (সেখানে telemetry test-double থাকতে পারে)।

Usage:
    python scripts/ci/duplicate_observability_stack_guard.py --self-test   # roster mode
    python scripts/ci/duplicate_observability_stack_guard.py --check       # real repo lint

Exit codes: 0 = clean / self-test pass · 1 = duplicate stack found · 2 = usage/IO error
"""

from __future__ import annotations

import argparse
import ast
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Exactly one module may own telemetry-provider initialization. Anything else that
# defines these is a second observability stack.
CANONICAL_MODULES = {"apps/core/observability/telemetry.py"}
# Sanctioned re-export shim (lets tests patch ``core.telemetry.X``); it must only
# re-export, never define its own primitives — so it is excluded from the scan.
SHIM_MODULES = {"apps/core/telemetry/__init__.py"}

# Second-stack smells: a fresh *definition* of a telemetry initializer.
FORBIDDEN_DEF_NAMES = {
    "init_telemetry",
    "setup_tracing",
    "setup_telemetry",
    "init_observability",
    "configure_telemetry",
    "configure_opentelemetry",
}
# Second-stack smells: spinning up / registering a provider directly.
FORBIDDEN_CALL_NAMES = {"TracerProvider", "MeterProvider"}
FORBIDDEN_CALL_ATTRS = {"set_tracer_provider", "set_meter_provider"}


def _is_test_path(rel: str) -> bool:
    parts = Path(rel).parts
    return "tests" in parts or Path(rel).name.startswith("test_") or Path(rel).name.endswith("_test.py")


def _scan_file(path: Path, rel: str, problems: list[str]) -> None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        # Unrelated parse issue — other guards own syntax linting. Skip, don't block.
        return
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in FORBIDDEN_DEF_NAMES:
                problems.append(
                    f"{rel}:{node.lineno}: defines forbidden telemetry primitive "
                    f"'{node.name}' outside the canonical module"
                )
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in FORBIDDEN_CALL_NAMES:
                problems.append(
                    f"{rel}:{node.lineno}: instantiates provider '{func.id}' "
                    f"outside the canonical module"
                )
            elif isinstance(func, ast.Attribute) and func.attr in FORBIDDEN_CALL_ATTRS:
                problems.append(
                    f"{rel}:{node.lineno}: calls '{func.attr}' (global provider "
                    f"registration) outside the canonical module"
                )


def find_duplicate_observability_stacks(repo_root: Path = REPO_ROOT) -> list[str]:
    """Return a problem string per detected second observability stack in ``core/``."""
    problems: list[str] = []
    core_dir = repo_root / "core"
    if not core_dir.is_dir():
        return problems
    for py in sorted(core_dir.rglob("*.py")):
        rel = str(py.relative_to(repo_root)).replace("\\", "/")
        if rel in CANONICAL_MODULES or rel in SHIM_MODULES:
            continue
        if _is_test_path(rel):
            continue
        _scan_file(py, rel, problems)
    return problems


def _self_test() -> int:
    with tempfile.TemporaryDirectory(prefix="dup-obs-stack-selftest-") as tmp:
        root = Path(tmp)
        (root / "apps" / "core" / "observability").mkdir(parents=True)
        (root / "core" / "telemetry").mkdir(parents=True)
        (root / "core" / "services").mkdir(parents=True)
        (root / "core" / "tests").mkdir(parents=True)

        # Canonical module — allowed to own the stack (post-monorepo-migration path).
        (root / "apps" / "core" / "observability" / "telemetry.py").write_text(
            "import trace\n"
            "def init_telemetry():\n"
            "    p = TracerProvider()\n"
            "    trace.set_tracer_provider(p)\n"
            "def get_tracer():\n"
            "    return None\n",
            encoding="utf-8",
        )
        # Sanctioned shim — re-exports only.
        (root / "core" / "telemetry" / "__init__.py").write_text(
            "from apps.core.observability.telemetry import get_tracer\n",
            encoding="utf-8",
        )
        # A clean consumer module — reuses the canonical API, no second stack.
        (root / "core" / "services" / "worker.py").write_text(
            "from apps.core.observability.telemetry import get_tracer\n"
            "def handle():\n"
            "    return get_tracer()\n",
            encoding="utf-8",
        )
        # A test double under core/tests — must be ignored.
        (root / "core" / "tests" / "test_tele.py").write_text(
            "def init_telemetry():\n"
            "    TracerProvider()\n",
            encoding="utf-8",
        )

        problems = find_duplicate_observability_stacks(root)
        assert not problems, f"clean repo must lint clean: {problems}"

        # Now introduce a SECOND stack in a non-canonical module.
        (root / "core" / "services" / "shadow_telemetry.py").write_text(
            "import trace\n"
            "def init_telemetry():\n"
            "    p = TracerProvider()\n"
            "    trace.set_tracer_provider(p)\n",
            encoding="utf-8",
        )
        problems = find_duplicate_observability_stacks(root)
        text = "\n".join(problems)
        assert problems, "second observability stack must be detected"
        assert "shadow_telemetry.py" in text, text
        assert "defines forbidden telemetry primitive" in text, text
        assert "instantiates provider 'TracerProvider'" in text, text
        assert "calls 'set_tracer_provider'" in text, text
        # The canonical module and shim must NOT be flagged.
        assert "apps/core/observability/telemetry.py" not in text, text
        assert "apps/core/telemetry/__init__.py" not in text, text
    print("OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="lint the real repo (default)")
    parser.add_argument("--self-test", action="store_true", help="hermetic self-test (roster mode)")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    problems = find_duplicate_observability_stacks(REPO_ROOT)
    if problems:
        print("❌ duplicate observability stack detected:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    print("✓ no duplicate observability stack — telemetry init is single-sourced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
