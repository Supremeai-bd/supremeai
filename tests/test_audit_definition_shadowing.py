"""tests/test_audit_definition_shadowing.py — the definition-shadowing gate.

`ops/ci/audit_definition_shadowing.py --check` runs in
`ops/ci/run_all_guards.py` (wired 2026-12-07, dead-code audit WIRE verdict).
These tests pin what it must catch, what it must ignore on purpose, that
`--check` is read-only, and the two real findings that were fixed when it was
wired so they cannot come back.

বাংলা মন্তব্য: একই নামের দ্বিতীয় def/class আগেরটাকে নিঃশব্দে বাতিল করে — এই
টেস্ট নিশ্চিত করে gate সেটা ধরে, ইচ্ছাকৃত প্যাটার্ন (setter/overload/register)
ছেড়ে দেয়, আর `--check` কোনো ফাইল লেখে না।
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "ops" / "ci"))

import audit_definition_shadowing as ads


def _write(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def _kinds(findings: list[dict[str, object]]) -> list[tuple[str, str]]:
    return sorted((str(f["kind"]), str(f["name"])) for f in findings)


# ── what it must catch ───────────────────────────────────────────────────────


def test_detects_module_level_function_redefinition(tmp_path: Path) -> None:
    path = _write(tmp_path, "m.py", "def f():\n    return 1\n\n\ndef f():\n    return 2\n")
    findings = ads.audit_file(path)
    assert _kinds(findings) == [("shadowed_def", "f")]
    assert findings[0]["first_line"] == 1 and findings[0]["line"] == 5


def test_detects_method_and_class_redefinition(tmp_path: Path) -> None:
    source = (
        "class A:\n"
        "    def connect(self):\n        return 'locked'\n"
        "    def connect(self):\n        return 'racy'\n"
        "\n\nclass A:\n    pass\n"
    )
    findings = ads.audit_file(_write(tmp_path, "m.py", source))
    assert _kinds(findings) == [("shadowed_class", "A"), ("shadowed_method", "connect")]


def test_detects_duplicate_dict_literal_key(tmp_path: Path) -> None:
    findings = ads.audit_file(_write(tmp_path, "m.py", "X = {'a': 1, 'b': 2, 'a': 3}\n"))
    assert _kinds(findings) == [("shadowed_dict_key", "'a'")]


# ── what it must ignore on purpose ───────────────────────────────────────────


def test_ignores_property_setter_and_deleter(tmp_path: Path) -> None:
    source = (
        "class A:\n"
        "    @property\n    def x(self):\n        return 1\n"
        "    @x.setter\n    def x(self, v):\n        pass\n"
        "    @x.deleter\n    def x(self):\n        pass\n"
    )
    assert ads.audit_file(_write(tmp_path, "m.py", source)) == []


def test_ignores_overload_stubs_and_singledispatch(tmp_path: Path) -> None:
    source = (
        "from functools import singledispatch\n"
        "from typing import overload\n\n"
        "@overload\ndef g(x: int) -> int: ...\n"
        "@overload\ndef g(x: str) -> str: ...\n"
        "def g(x):\n    return x\n\n"
        "@singledispatch\ndef h(x):\n    return x\n"
        "@h.register\ndef h(x: int):\n    return x\n"
    )
    assert ads.audit_file(_write(tmp_path, "m.py", source)) == []


def test_ignores_conditional_definitions(tmp_path: Path) -> None:
    """try/except or if/else fallbacks define a name once per branch."""
    source = (
        "try:\n    def f():\n        return 1\nexcept ImportError:\n"
        "    def f():\n        return 2\n"
    )
    assert ads.audit_file(_write(tmp_path, "m.py", source)) == []


def test_tests_and_examples_dirs_are_not_scanned(tmp_path: Path, monkeypatch) -> None:
    dup = "def f():\n    pass\n\n\ndef f():\n    pass\n"
    _write(tmp_path, "pkg/tests/test_x.py", dup)
    _write(tmp_path, "pkg/examples/demo.py", dup)
    monkeypatch.chdir(tmp_path)
    assert ads.iter_python_files(("pkg",)) == []


# ── --check: read-only gate ──────────────────────────────────────────────────


def _run_main(monkeypatch, *argv: str) -> int:
    monkeypatch.setattr(sys, "argv", ["audit_definition_shadowing.py", *argv])
    return ads.main()


def test_check_fails_on_a_finding_and_writes_nothing(tmp_path: Path, monkeypatch, capsys) -> None:
    _write(tmp_path, "pkg/m.py", "def f():\n    pass\n\n\ndef f():\n    pass\n")
    monkeypatch.chdir(tmp_path)
    assert _run_main(monkeypatch, "--check", "pkg") == 1
    out = capsys.readouterr().out
    assert "SHADOWED: pkg/m.py:5 shadowed_def 'f'" in out
    assert not (tmp_path / "ci-reports").exists(), "--check must be read-only"


def test_check_passes_on_a_clean_tree(tmp_path: Path, monkeypatch, capsys) -> None:
    _write(tmp_path, "pkg/m.py", "def f():\n    pass\n\n\ndef g():\n    pass\n")
    monkeypatch.chdir(tmp_path)
    assert _run_main(monkeypatch, "--check", "pkg") == 0
    assert "OK: 0 finding(s)" in capsys.readouterr().out
    assert not (tmp_path / "ci-reports").exists()


def test_check_with_baseline_only_fails_on_new_findings(tmp_path: Path, monkeypatch) -> None:
    _write(tmp_path, "pkg/m.py", "def f():\n    pass\n\n\ndef f():\n    pass\n")
    monkeypatch.chdir(tmp_path)
    baseline = tmp_path / "baseline.json"
    assert _run_main(monkeypatch, "--update-baseline", str(baseline), "pkg") == 0
    assert json.loads(baseline.read_text(encoding="utf-8"))["entries"]
    assert _run_main(monkeypatch, "--check", "--baseline", str(baseline), "pkg") == 0
    _write(tmp_path, "pkg/n.py", "class A:\n    pass\n\n\nclass A:\n    pass\n")
    assert _run_main(monkeypatch, "--check", "--baseline", str(baseline), "pkg") == 1


def test_default_roots_are_existing_first_party_trees() -> None:
    """The old defaults (backend/, tools/) no longer exist — a bare run scanned only ops/."""
    for root in ads.DEFAULT_ROOTS:
        assert (REPO_ROOT / root).is_dir(), f"default root {root!r} does not exist"
    # বাংলা: monorepo লেআউটে first-party গাছগুলো apps/* ও ops/ci-এ।
    assert {"apps/core", "apps/gateway", "apps/browser", "ops/ci"} <= set(ads.DEFAULT_ROOTS)


def test_gate_is_wired_into_the_guard_roster() -> None:
    from run_all_guards import GUARDS, is_fast

    entry = ["python", "ops/ci/audit_definition_shadowing.py", "--check"]
    assert entry in GUARDS
    assert is_fast(entry)


# ── the two real findings fixed when the gate was wired ──────────────────────


def _top_level_defs(rel: str, name: str) -> list[ast.AST]:
    tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
    return [
        n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    ]


def test_quarantine_decision_is_defined_once_with_domain_scope() -> None:
    defs = _top_level_defs("ops/ci/admin_sovereignty_guard.py", "quarantine_decision")
    assert len(defs) == 1
    kwonly = {a.arg for a in defs[0].args.kwonlyargs}
    assert {"issue_domain", "agent_allowed_domains"} <= kwonly


@pytest.mark.parametrize("name", ["main", "smoketest_main"])
def test_test_runners_entry_points_are_distinct(name: str) -> None:
    assert len(_top_level_defs("ops/testing/test_runners.py", name)) == 1
