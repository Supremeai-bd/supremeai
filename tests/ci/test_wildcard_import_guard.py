"""Wildcard-import ratchet guard-এর unit tests (audit Phase 1.3, 2026-12-28)."""

from __future__ import annotations

import json

import pytest

from ops.ci.wildcard_import_guard import (
    BASELINE_PATH,
    evaluate,
    main,
    scan,
)


def test_real_tree_matches_pinned_baseline(tmp_path, monkeypatch):
    """--check আসল tree-তে র‍্যাচেট ধরে রাখে — pinned baseline-এর সঙ্গে হুবহু মিল।"""
    monkeypatch.setattr(
        "ops.ci.wildcard_import_guard.BASELINE_PATH", tmp_path / "baseline.json"
    )
    current = scan()
    payload = {
        "_comment": "test pin",
        "generated_by": "ops/ci/wildcard_import_guard.py",
        "modules": current,
    }
    (tmp_path / "baseline.json").write_text(json.dumps(payload), encoding="utf-8")
    assert main(["--check"]) == 0


def test_growth_fails_ratchet(tmp_path, monkeypatch, capsys):
    """একই ফাইলে wildcard বাড়লে fail — stale (কম) baseline হলে main() গেট fail।

    Tree-independent (2026-12-28: real tree wildcard-free, baseline empty):
    scan() monkeypatch করে synthetic current/baseline দিয়ে গেট-পথ প্রমাণ করা হয়।
    """
    monkeypatch.setattr(
        "ops.ci.wildcard_import_guard.BASELINE_PATH", tmp_path / "baseline.json"
    )
    current = {"apps/example.py": 2}
    stale = {"apps/example.py": 1}  # ইচ্ছাকৃত stale — বাস্তবে বেশি
    monkeypatch.setattr(
        "ops.ci.wildcard_import_guard.scan", lambda *a, **k: dict(current)
    )
    payload = {"modules": stale}
    (tmp_path / "baseline.json").write_text(json.dumps(payload), encoding="utf-8")
    # evaluate সরাসরি প্রমাণ করি: growth detect হয় এবং ফাইলনেম বহন করে
    problems = evaluate(current, stale)
    assert any("GROWTH" in p and "apps/example.py" in p for p in problems)
    # main() গেট পথেও একই র‍্যাচেট fail করে
    assert main(["--check"]) == 1
    assert "GROWTH" in capsys.readouterr().out


def test_new_file_fails_ratchet():
    """নতুন ফাইলে wildcard import হলে NEW ভায়োলেশন।"""
    problems = evaluate({"apps/newmod.py": 2}, {})
    assert problems == ["NEW wildcard-import file: apps/newmod.py (2)"]


def test_shrink_is_free():
    """wildcard কমলে/ফাইল মুছলে সমস্যা নেই — modules may leave freely।"""
    assert evaluate({}, {"apps/old.py": 4}) == []
    assert evaluate({"apps/old.py": 1}, {"apps/old.py": 4}) == []


def test_self_test_passes():
    from ops.ci.wildcard_import_guard import _self_test

    assert _self_test() == 0


def test_string_literal_not_counted(tmp_path):
    """docstring/string-এর 'from x import *' গোনা হয় না (line-anchored regex)।"""
    app = tmp_path / "apps" / "lit"
    app.mkdir(parents=True)
    (app / "doc.py").write_text(
        'DOC = """from q import * inside string"""\nM = "from r import *"\n',
        encoding="utf-8",
    )
    assert scan(("apps",), root=tmp_path) == {}


def test_baseline_file_exists_with_generator_note():
    """pinned baseline tracked থাকে এবং generator note বহন করে।"""
    assert BASELINE_PATH.is_file()
    doc = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert doc.get("generated_by") == "ops/ci/wildcard_import_guard.py"
    # 2026-12-28 wildcard elimination: every site removed, baseline floors at
    # empty (the ratchet still fail-closes on any NEW file / growth above 0).
    assert isinstance(doc.get("modules"), dict) and doc["modules"] == {}


@pytest.mark.parametrize(
    "line,counted",
    [
        ("from x import *", True),
        ("    from pkg.mod import *", True),
        ("\tfrom a.b import *", True),
        ('NOTE = "from x import *"', False),
        ("# from x import *", False),
        ("from x import y", False),
        ("import *", False),
        ("from x import *  # noqa: F403", True),
    ],
)
def test_regex_edges(line, counted):
    from ops.ci.wildcard_import_guard import WILDCARD_RE

    assert bool(WILDCARD_RE.match(line)) is counted
