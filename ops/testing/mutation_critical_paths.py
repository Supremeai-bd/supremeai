"""Critical-path classification helpers for mutation_testing.py (issue #1872)."""

from __future__ import annotations

import importlib.util
import logging
from fnmatch import fnmatch
from pathlib import Path

logger = logging.getLogger(__name__)
BILLING_GLOBS = ("*billing*", "*credit*", "*finops*", "*payment*", "*pricing*", "*topup*")


def load_critical_path_classes() -> dict[str, set[str]]:
    """tiny_brain_pr_guard থেকে GATE/SECRET শ্রেণি import।"""
    try:
        guard_path = Path(__file__).resolve().parents[2] / "ops" / "ci" / "tiny_brain_pr_guard.py"  # #2567: scripts/ci -> ops/ci (was silently empty classes)
        spec = importlib.util.spec_from_file_location("tiny_brain_pr_guard", guard_path)
        mod = importlib.util.module_from_spec(spec)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {guard_path}")
        spec.loader.exec_module(mod)
        return {
            "auth_security": set(mod.GATE_PATHS) | set(mod.GATE_LIST_PATHS) | set(mod.SECRET_PATHS) | set(mod.SECRET_PREFIXES),
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"tiny_brain_pr_guard path classes unavailable ({exc!r}) — critical set empty")
        return {"auth_security": set()}


def classify_changed_paths(changed: set[str], classes: dict[str, set[str]]) -> dict[str, list[str]]:
    """changed ফাইলগুলোকে critical-path শ্রেণিতে বিন্যাস করে (auth_security, billing)।"""
    hits: dict[str, list[str]] = {}
    for path in sorted(changed):
        matched_classes: list[str] = []
        for entry in classes.get("auth_security", set()):
            if path == entry or path.startswith(entry):
                matched_classes.append("auth_security")
                break
        if any(fnmatch(path, pat) or fnmatch(Path(path).name, pat) for pat in BILLING_GLOBS):
            matched_classes.append("billing")
        for cls in matched_classes:
            hits.setdefault(cls, []).append(path)
    return hits


def run_cli(runner_cls: type, default_threshold: float) -> None:
    """CLI entry point for mutation_testing.py."""
    import argparse
    import asyncio
    import inspect
    import shlex
    import subprocess  # nosec B404
    import sys

    # বাংলা (#2265): workflow `_nightly-tests.yml` স্টেপটি `--timeout 60` পাঠায়,
    # কিন্তু argparse-এ ফ্ল্যাগটি ছিল না → `unrecognized arguments` exit 2 (লাল annotation)।
    # ডিফল্ট runner-এর সিগনেচার থেকে (mutation_testing.MUTANT_TIMEOUT) — hard-code নয়।
    try:
        timeout_default = int(inspect.signature(runner_cls.__init__).parameters["timeout"].default)
    except (KeyError, TypeError, ValueError):
        timeout_default = 30

    parser = argparse.ArgumentParser(
        description="SupremeAI 2.0 — Mutation Testing Engine",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--target", "-t", required=True, help="Target Python file or directory")
    parser.add_argument("--recursive", "-r", action="store_true", help="Process directory recursively")
    parser.add_argument("--threshold", "-th", type=float, default=default_threshold, help="Min mutation score (%%)")
    parser.add_argument("--parallel", "-p", type=int, default=4, help="Parallel workers")
    parser.add_argument("--timeout", type=int, default=timeout_default, help="Per-mutant test timeout (seconds)")
    parser.add_argument("--test-command", default="", help="Comma-separated test command")
    parser.add_argument("--changed-since", default="", help="Git ref to diff changed .py files against")
    parser.add_argument("--max-mutants", type=int, default=60, help="Hard cap on total mutants")
    parser.add_argument("--advisory", action="store_true", help="Report only; never exit 1")
    args = parser.parse_args()

    only_files: set[str] | None = None
    critical_hits: dict[str, list[str]] = {}
    if args.changed_since:
        try:
            diff = subprocess.run(  # nosec B603 B607 - static git argv, shell=False
                ["git", "diff", "--name-only", "--diff-filter=ACMR", args.changed_since],
                capture_output=True, text=True, timeout=30, check=True,
            )
            changed = {ln.strip() for ln in diff.stdout.splitlines() if ln.strip().endswith(".py")}
        except Exception as exc:  # noqa: BLE001
            print(f"Error: git diff --name-only {args.changed_since} failed: {exc}")
            sys.exit(2)
        only_files = changed
        critical_hits = classify_changed_paths(changed, load_critical_path_classes())
        logger.info(f"--changed-since {args.changed_since}: {len(changed)} python file(s) changed")
        for cls, paths in critical_hits.items():
            logger.info(f"  critical[{cls}]: {', '.join(paths)}")

    # বাংলা (#2265): workflow স্পেসসহ পুরো কমান্ড এক অংশে পাঠায় — comma-split একটি
    # argv element বানাত আর subprocess-এ FileNotFoundError হতো; তাই প্রতি অংশ shlex-split।
    test_command = [
        token
        for part in args.test_command.split(",")
        for token in shlex.split(part.strip())
    ] or None
    enforce = bool(args.changed_since and critical_hits) and not args.advisory

    async def _run() -> None:
        runner = runner_cls(
            threshold=args.threshold, parallel=args.parallel, test_command=test_command,
            timeout=args.timeout, only_files=only_files, max_mutants=max(0, args.max_mutants),
        )
        target_path = Path(args.target)
        if target_path.is_file():
            if only_files is not None and str(target_path) not in only_files:
                logger.info(f"{target_path} not in --changed-since set — nothing to mutate (advisory)")
                return
            result = await runner.run(str(target_path))
            runner._print_result(result)
            json_file, html_file = runner.generate_report(result)
            print(f"\n📄 Reports:\n   JSON: {json_file}\n   HTML: {html_file}")
            if enforce and not result.is_acceptable:
                sys.exit(1)
        elif target_path.is_dir():
            results = await runner.run_directory(str(target_path), recursive=args.recursive)
            avg_score = sum(r.mutation_score for r in results) / len(results) if results else 0
            print(f"\n{'='*60}\n🧬 Aggregate Mutation Test Summary\n{'='*60}")
            print(f"Files Tested: {len(results)} | Avg Score: {avg_score:.1f}%")
            if enforce and avg_score < args.threshold:
                sys.exit(1)
        else:
            print(f"Error: Target not found: {args.target}")
            sys.exit(1)

    asyncio.run(_run())
