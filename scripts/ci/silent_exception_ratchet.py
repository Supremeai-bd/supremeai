#!/usr/bin/env python3
"""Silent-exception ratchet: repo-wide AST count that can only go down (Issue #1051, step 3).

বাংলা মন্তব্য: `scripts/ops/detect_silent_errors.py` (nightly) শুধু নতুন **high**
ফাইন্ডিং-এ ফেল করে। `bare-except` ও `except-pass` সেখানে *medium*, তাই এগুলো
নীরবে বাড়তে পারত। এই guard সেই ফাঁক বন্ধ করে, এবং PR fast-lane-এ চলে।

What counts as a silent site (AST, not grep, so comments, docstrings and string
fixtures inside detector code never match, which was the #1051 over-count):

  1. a bare ``except:`` (any body; it also catches KeyboardInterrupt/SystemExit);
  2. ``except Exception`` / ``except BaseException`` (alone or inside a tuple)
     whose body is only ``pass`` or bare constants (``...``, a docstring).

Scope: every git-tracked ``*.py`` except test files (``tests/``, ``test/``,
``test_*.py``, ``*_test.py``, ``conftest.py``). Test teardown idioms are not
the risk #1051 describes.

Ratchet contract (fail-closed):
  * a file not in the baseline gains a silent site            -> FAIL
  * a baselined file's count grows                             -> FAIL
  * baseline missing or unreadable                             -> FAIL
  * shrinking always passes; it is reported so the baseline can be
    tightened with ``--update-baseline`` in the same PR.

Usage:
  python scripts/ci/silent_exception_ratchet.py --check
  python scripts/ci/silent_exception_ratchet.py --self-test
  python scripts/ci/silent_exception_ratchet.py --update-baseline   # reviewed PR only
Stdlib-only, offline.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).resolve().parent / "silent_exception_ratchet_baseline.json"
BROAD_NAMES = frozenset({"Exception", "BaseException"})
TEST_DIR_NAMES = frozenset({"tests", "test", "__tests__"})


def is_test_path(rel: str) -> bool:
    """বাংলা মন্তব্য: টেস্ট-ফাইল স্কোপের বাইরে; teardown-এর `except: pass` গ্রহণযোগ্য রীতি।"""
    parts = rel.split("/")
    name = parts[-1]
    return (
        any(p in TEST_DIR_NAMES for p in parts[:-1])
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
    )


def _is_broad(node: ast.expr | None) -> bool:
    if isinstance(node, ast.Name):
        return node.id in BROAD_NAMES
    if isinstance(node, ast.Tuple):
        return any(isinstance(e, ast.Name) and e.id in BROAD_NAMES for e in node.elts)
    return False


def _body_is_silent(body: list[ast.stmt]) -> bool:
    # বাংলা মন্তব্য: শুধু pass / `...` / docstring মানে কোনো লগ, re-raise বা রিকভারি নেই।
    return all(
        isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
        for s in body
    )


def count_silent_sites(source: str) -> int:
    """Pure function: number of silent exception handlers in ``source``.

    Raises SyntaxError for unparseable source; the caller decides how to treat it.
    """
    tree = ast.parse(source)
    total = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if node.type is None or (_is_broad(node.type) and _body_is_silent(node.body)):
            total += 1
    return total


def tracked_python_files(root: Path) -> list[str]:
    out = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
        ["git", "-C", str(root), "ls-files", "-z", "--", "*.py"],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8", errors="replace")
    return sorted(p for p in out.split("\0") if p)


def scan(root: Path, files: list[str] | None = None) -> dict[str, int]:
    """Return ``{repo-relative path: silent-site count}`` for files with count > 0."""
    result: dict[str, int] = {}
    for rel in files if files is not None else tracked_python_files(root):
        if is_test_path(rel):
            continue
        path = root / rel
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # deleted in the working tree / binary: nothing to count
        try:
            n = count_silent_sites(source)
        except SyntaxError:
            # বাংলা মন্তব্য: Py2/টেমপ্লেট ফাইল পার্স হয় না; সেগুলো অন্য গেটের দায়িত্ব।
            continue
        if n:
            result[rel] = n
    return result


def compare(baseline: dict[str, int], live: dict[str, int]) -> tuple[list[str], list[str]]:
    """Pure function: (failures, improvements)."""
    failures: list[str] = []
    improvements: list[str] = []
    for rel, n in sorted(live.items()):
        base = baseline.get(rel, 0)
        if n > base:
            where = "new file" if rel not in baseline else f"baseline {base}"
            failures.append(f"{rel}: {n} silent except site(s) ({where})")
    for rel, base in sorted(baseline.items()):
        n = live.get(rel, 0)
        if n < base:
            improvements.append(f"{rel}: {base} -> {n}")
    return failures, improvements


def load_baseline(path: Path) -> dict[str, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    sites = data["sites"]
    if not isinstance(sites, dict) or not all(isinstance(v, int) for v in sites.values()):
        raise ValueError("baseline 'sites' must map path -> int")
    return sites


def write_baseline(path: Path, live: dict[str, int]) -> None:
    payload = {
        "_doc": (
            "Silent-exception ratchet ceiling (Issue #1051). Counts may only go down. "
            "Regenerate with `python scripts/ci/silent_exception_ratchet.py --update-baseline` "
            "in a reviewed PR."
        ),
        "total": sum(live.values()),
        "sites": dict(sorted(live.items())),
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run_check(root: Path, baseline_path: Path) -> int:
    try:
        baseline = load_baseline(baseline_path)
    except FileNotFoundError:
        print(f"::error::silent_exception_ratchet: baseline missing: {baseline_path}")
        return 1
    except (OSError, ValueError, KeyError) as exc:
        print(f"::error::silent_exception_ratchet: baseline unreadable ({exc.__class__.__name__}), fail-closed")
        return 1
    live = scan(root)
    failures, improvements = compare(baseline, live)
    if improvements:
        print("silent_exception_ratchet: improved (tighten with --update-baseline):")
        for line in improvements:
            print(f"  - {line}")
    if failures:
        print("::error::silent_exception_ratchet: new silent exception handler(s):")
        for line in failures:
            print(f"  - {line}")
        print(
            "  Fix: catch a specific exception and log it (logger.debug(..., exc_info=True) at minimum), "
            "or re-raise. Bare `except:` also swallows KeyboardInterrupt/SystemExit."
        )
        return 1
    print(
        f"silent_exception_ratchet: PASS ({sum(live.values())} site(s) in {len(live)} file(s), "
        f"ceiling {sum(baseline.values())})"
    )
    return 0


def _self_test() -> int:
    """Hermetic contract proof: detection rules + every ratchet branch."""
    # ১. শনাক্তকরণ নিয়ম
    assert count_silent_sites("try:\n    x()\nexcept:\n    log()\n") == 1, "bare except always counts"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert count_silent_sites("try:\n    x()\nexcept Exception:\n    pass\n") == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert count_silent_sites("try:\n    x()\nexcept BaseException as e:\n    ...\n") == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert count_silent_sites("try:\n    x()\nexcept (ValueError, Exception):\n    'why'\n") == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert count_silent_sites("try:\n    x()\nexcept Exception:\n    logger.debug('s', exc_info=True)\n") == 0  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert count_silent_sites("try:\n    x()\nexcept ValueError:\n    pass\n") == 0, "narrow catch is a decision"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert count_silent_sites("try:\n    x()\nexcept Exception:\n    raise\n") == 0  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert count_silent_sites("s = 'except:\\n    pass'\n# except: pass\n") == 0, "strings/comments never match"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert count_silent_sites(  # nosec B101 - hermetic self-test sanity assert (no untrusted input)
        "try:\n    a()\nexcept:\n    pass\ntry:\n    b()\nexcept Exception:\n    pass\n"
    ) == 2

    # ২. টেস্ট-পাথ স্কোপ
    assert is_test_path("core/tests/x.py") and is_test_path("a/test_x.py") and is_test_path("conftest.py")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert is_test_path("a/x_test.py") and not is_test_path("core/testing_utils.py")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # ৩. র‍্যাচেট শাখা
    base = {"a.py": 2}
    assert compare(base, {"a.py": 2}) == ([], [])  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    fails, imp = compare(base, {"a.py": 1})
    assert not fails and imp == ["a.py: 2 -> 1"], "shrink passes and is reported"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    fails, _ = compare(base, {"a.py": 3})
    assert fails and "baseline 2" in fails[0], "growth in a baselined file fails"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    fails, _ = compare(base, {"a.py": 2, "b.py": 1})
    assert fails and "new file" in fails[0], "new offending file fails"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # ৪. এন্ড-টু-এন্ড: অস্থায়ী git রিপো + fail-closed baseline
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        subprocess.run(["git", "init", "-q", str(root)], check=True)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
        (root / "pkg").mkdir()
        (root / "pkg" / "m.py").write_text("try:\n    x()\nexcept:\n    pass\n", encoding="utf-8")
        (root / "pkg" / "test_m.py").write_text("try:\n    x()\nexcept:\n    pass\n", encoding="utf-8")
        (root / "bad.py").write_text("def (:\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
        assert scan(root) == {"pkg/m.py": 1}, "test files and unparseable files are skipped"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

        def quiet_check(bl_path: Path) -> int:
            # বাংলা মন্তব্য: ইচ্ছাকৃত fail-কেসের `::error::` CI-তে ভুয়া annotation বানাবে; তাই চেপে রাখি।
            with contextlib.redirect_stdout(io.StringIO()):
                return run_check(root, bl_path)

        missing = root / "absent.json"
        assert quiet_check(missing) == 1, "missing baseline fails closed"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        corrupt = root / "corrupt.json"
        corrupt.write_text("{not json", encoding="utf-8")
        assert quiet_check(corrupt) == 1, "corrupt baseline fails closed"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

        bl = root / "baseline.json"
        write_baseline(bl, scan(root))
        assert quiet_check(bl) == 0  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        (root / "pkg" / "n.py").write_text("try:\n    y()\nexcept Exception:\n    pass\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
        assert quiet_check(bl) == 1, "a new silent site must fail"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    print("silent_exception_ratchet self-test: PASS (detection + 4 ratchet branches + fail-closed baseline)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Silent-exception ratchet (#1051)")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="fail if any file gains a silent site")
    mode.add_argument("--self-test", action="store_true", help="hermetic contract proof")
    mode.add_argument("--update-baseline", action="store_true", help="rewrite the ceiling (reviewed PR only)")
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    if args.update_baseline:
        live = scan(REPO_ROOT)
        write_baseline(args.baseline, live)
        print(f"silent_exception_ratchet: baseline written ({sum(live.values())} site(s), {len(live)} file(s))")
        return 0
    return run_check(REPO_ROOT, args.baseline)


if __name__ == "__main__":
    sys.exit(main())
