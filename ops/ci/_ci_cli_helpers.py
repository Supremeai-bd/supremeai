"""Shared self-test and violation-CLI helpers for ops/ci guard scripts.

বাংলা মন্তব্য: একাধিক ops/ci গার্ডে একই `expect()` ও `main()` বয়লারপ্লেট
ডুপ্লিকেট না করে এক জায়গায় রাখা (DRY + zero-clone regression guard)।
"""
from __future__ import annotations

import sys
from collections.abc import Callable


class SelfTestRunner:
    """Collects pass/fail expectations for guard ``--self-test`` routines."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.ok = True

    def expect(self, label: str, violations: list[str], should_fail: bool) -> None:
        good = (len(violations) > 0) == should_fail
        self.ok = self.ok and good
        print(f"self-test {label}: {'OK' if good else 'FAIL'} ({len(violations)} violation(s))")
        if not good:
            for item in violations:
                print(f"  ! {item}")

    def record(self, label: str, passed: bool, detail: str = "") -> None:
        self.ok = self.ok and passed
        suffix = f" ({detail})" if detail else ""
        print(f"self-test {label}: {'OK' if passed else 'FAIL'}{suffix}")

    def finish(self) -> int:
        print(f"{self.name} self-test:", "OK" if self.ok else "FAIL")
        return 0 if self.ok else 1


def run_violation_cli(
    label: str,
    ok_message: str,
    check_fn: Callable[[], list[str]],
    self_test_fn: Callable[[], int],
    argv: list[str] | None = None,
) -> int:
    """Standard CLI entrypoint for guards that support ``--self-test`` and violation lists."""
    args = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in args:
        return self_test_fn()
    violations = check_fn()
    if violations:
        print(f"{label}: {len(violations)} violation(s)")
        for item in violations:
            print(f"  FAIL {item}")
        return 1
    print(f"{label}: {ok_message}")
    return 0


def make_say(as_json: bool) -> Callable[..., None]:
    """Return a printer targeting stderr in --json mode and stdout otherwise."""
    stream = sys.stderr if as_json else sys.stdout

    def _say(*args: object, **kwargs: object) -> None:
        print(*args, file=stream, **kwargs)  # type: ignore[call-overload]

    return _say


def run_self_test_cli(fn, *, as_json: bool) -> int:
    """Run a guard's self_test(as_json=...) and emit standard JSON envelope when requested."""
    import json

    rc = fn(as_json=as_json)
    if as_json:
        print(json.dumps({"self_test_ok": rc == 0}, ensure_ascii=False))
    return rc
