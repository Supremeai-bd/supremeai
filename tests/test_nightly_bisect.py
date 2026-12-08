"""Unit & end-to-end tests for scripts/ci/nightly_bisect.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from scripts.ci.nightly_bisect import (
    BisectResult,
    bisect_nodeid,
    extract_pr_number,
    find_new_failures,
    format_report,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_temp_repo(tmp_path: Path) -> tuple[Path, list[str]]:
    """৫টি commit-এর একটি মিনি git repo তৈরি করে; commit #3-এ bug ঢোকানো হয়।"""
    repo = tmp_path / "mini_repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@supremeai.local")
    _git(repo, "config", "user.name", "Test Bot")

    shas: list[str] = []
    # বাংলা মন্তব্য: commit 1 ও 2-এ value=1 (পাস), commit 3..5-এ value=0 (ফেইল)
    specs = [
        ("1", "chore: initial working state (#101)"),
        ("1", "feat: harmless change (#102)"),
        ("0", "fix: introduce regression (#999)"),
        ("0", "docs: update readme (#104)"),
        ("0", "chore: cleanup (#105)"),
    ]
    for idx, (val, msg) in enumerate(specs, start=1):
        (repo / "state.txt").write_text(f"{val}\ncommit-{idx}\n", encoding="utf-8")
        _git(repo, "add", "state.txt")
        _git(repo, "commit", "-m", msg)
        shas.append(_git(repo, "rev-parse", "HEAD"))
    return repo, shas


def test_find_new_failures_returns_only_baseline_diff(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.json"
    current = tmp_path / "current.json"
    baseline.write_text(json.dumps({"known_red": ["tests/test_a.py::test_old"]}), encoding="utf-8")
    current.write_text(
        json.dumps(
            {
                "known_red": [
                    "tests/test_a.py::test_old",
                    "tests/test_b.py::test_new",
                    "not_a_python_node",
                ]
            }
        ),
        encoding="utf-8",
    )
    assert find_new_failures(current, baseline) == ["tests/test_b.py::test_new"]


def test_extract_pr_number() -> None:
    assert extract_pr_number("fix(ci): harden queue (#1861)") == "1861"
    assert extract_pr_number("chore: no pr ref") is None


def test_bisect_nodeid_pinpoints_exact_culprit_commit(tmp_path: Path) -> None:
    repo, shas = _init_temp_repo(tmp_path)
    check_cmd = [
        sys.executable,
        "-c",
        "import pathlib, sys; sys.exit(0 if pathlib.Path('state.txt').read_text().splitlines()[0].strip() == '1' else 1)",
    ]
    res = bisect_nodeid(
        "tests/test_dummy.py::test_state",
        cwd=repo,
        good_ref=shas[0],
        max_steps=6,
        test_cmd_template=check_cmd,
    )
    assert res.status == "found"
    assert res.culprit_sha == shas[2]
    assert res.pr_number == "999"
    # repo অবশ্যই মূল HEAD-এ ফিরে এসেছে (detached bisect state নেই)
    assert _git(repo, "rev-parse", "HEAD") == shas[-1]


def test_bisect_skips_when_already_red_at_good_base(tmp_path: Path) -> None:
    repo, shas = _init_temp_repo(tmp_path)
    always_fail = [sys.executable, "-c", "import sys; sys.exit(1)"]
    res = bisect_nodeid(
        "tests/test_dummy.py::test_always_red",
        cwd=repo,
        good_ref=shas[0],
        max_steps=4,
        test_cmd_template=always_fail,
    )
    assert res.status == "skipped_already_red"
    assert _git(repo, "rev-parse", "HEAD") == shas[-1]


def test_bisect_skips_when_flaky_passes_on_head_retry(tmp_path: Path) -> None:
    repo, shas = _init_temp_repo(tmp_path)
    always_pass = [sys.executable, "-c", "import sys; sys.exit(0)"]
    res = bisect_nodeid(
        "tests/test_dummy.py::test_flaky",
        cwd=repo,
        good_ref=shas[0],
        max_steps=4,
        test_cmd_template=always_pass,
    )
    assert res.status == "skipped_flaky"


def test_format_report_renders_markdown_table() -> None:
    md = format_report(
        [
            BisectResult(
                nodeid="tests/test_x.py::test_one",
                status="found",
                culprit_sha="abcdef1234567890",
                culprit_subject="fix: regression (#42)",
                culprit_author="Bot",
                pr_number="42",
                steps_run=3,
            )
        ],
        total_new_failures=1,
        good_base="1234567890abcdef",
    )
    assert "### 🔎 Nightly On-Failure `git bisect` Report" in md
    assert "`abcdef1234`" in md
    assert "#42" in md
