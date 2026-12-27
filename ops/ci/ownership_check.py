# বাংলা মন্তব্য: CODEOWNERS (Tier A hard admin-only) ownership যাচাই — প্রতিটা
# pattern অন্তত একটা tracked file মেলাতে হবে, owner ছাড়া pattern চলবে না,
# আর Tier A কোনোভাবেই পুরো tree গিলে ফেলবে না (broad-pattern guard)।
"""CODEOWNERS ownership verification (P1).

`.github/CODEOWNERS` declares Tier A (hard admin-only) governance files.
Tier B is deliberately everything else (per the file's own policy header),
so this guard does NOT demand universal coverage — it verifies that what
Tier A claims actually exists and stays narrow:

  1. Every CODEOWNERS pattern matches >= 1 tracked file (no stale paths
     after renames/reorgs).
  2. Every pattern has at least one owner token.
  3. No pattern is tree-wide (`**`, `*`, `/*`) — Tier A must stay surgical.

Usage:
  python3 ops/ci/ownership_check.py            # real check (exit 1 on violation)
  python3 ops/ci/ownership_check.py --self-test
"""

from __future__ import annotations

import fnmatch
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODEOWNERS_PATH = ROOT / ".github" / "CODEOWNERS"

BROAD_PATTERNS = {"", "*", "**", "/*", "/**"}


def parse_codeowners(text: str) -> list[tuple[str, list[str]]]:
    """(pattern, owners) pairs; comments and blanks skipped."""
    entries: list[tuple[str, list[str]]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        entries.append((parts[0], parts[1:]))
    return entries


def _matches(pattern: str, path: str) -> bool:
    pat = pattern.lstrip("/")
    if pat.endswith("/**"):
        prefix = pat[:-3]
        return path == prefix or path.startswith(prefix + "/")
    if pat.endswith("/"):
        return path.startswith(pat)
    if "/" not in pat:
        return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pat)
    return fnmatch.fnmatchcase(path, pat)


def evaluate(entries: list[tuple[str, list[str]]], tracked: list[str]) -> list[str]:
    violations: list[str] = []
    for pattern, owners in entries:
        where = f"CODEOWNERS {pattern!r}"
        if pattern in BROAD_PATTERNS:
            violations.append(f"{where}: tree-wide pattern would swallow Tier B")
            continue
        if not owners:
            violations.append(f"{where}: no owner assigned")
        if not any(_matches(pattern, p) for p in tracked):
            violations.append(f"{where}: pattern matches no tracked file (stale?)")
    return violations


def _tracked_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files"],
        capture_output=True, text=True, check=True,
    )
    return [ln for ln in out.stdout.splitlines() if ln.strip()]


def check(root: Path = ROOT) -> list[str]:
    entries = parse_codeowners((root / ".github" / "CODEOWNERS").read_text(encoding="utf-8"))
    return evaluate(entries, _tracked_files(root))


def _self_test() -> int:
    ok = True

    def expect(label: str, violations: list[str], should_fail: bool) -> None:
        nonlocal ok
        failed = len(violations) > 0
        good = failed == should_fail
        ok = ok and good
        print(f"self-test {label}: {'OK' if good else 'FAIL'} "
              f"({len(violations)} violation(s))")
        if not good:
            for v in violations:
                print(f"  ! {v}")

    # NOTE: fixture paths are synthetic on purpose. The architecture
    # guardian turns clean "*.py" path literals into string edges; using a
    # real SCC member's path here (e.g. the merge gate) would pull this
    # module into a frozen cycle component. evaluate() is path-agnostic.
    tracked = [
        ".github/CODEOWNERS",
        ".github/constitution/gates.md",
        "ops/ci/example_gate.py",
        "sample/routes/admin_example.py",
        "sample/browser_main.py",
    ]
    good = parse_codeowners(
        "# comment line\n"
        ".github/CODEOWNERS @paykaribazaronline\n"
        ".github/constitution/** @paykaribazaronline\n"
        "ops/ci/example_gate.py @paykaribazaronline\n"
        "sample/routes/admin_example.py @paykaribazaronline\n"
    )
    expect("valid Tier A passes", evaluate(good, tracked), False)
    expect("stale path caught",
           evaluate([("ops/ci/renamed_gate.py", ["@owner"])], tracked), True)
    expect("ownerless pattern caught",
           evaluate([("ops/ci/example_gate.py", [])], tracked), True)
    expect("tree-wide pattern caught",
           evaluate([("**", ["@owner"])], tracked), True)
    expect("directory prefix pattern matches",
           evaluate([(".github/constitution/**", ["@owner"])], tracked), False)

    print("ownership_check self-test:", "OK" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in argv:
        return _self_test()
    violations = check()
    if violations:
        print(f"ownership: {len(violations)} violation(s)")
        for v in violations:
            print(f"  FAIL {v}")
        return 1
    print("ownership: OK (CODEOWNERS Tier A patterns live, owned, and narrow)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
