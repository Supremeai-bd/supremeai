"""Clone-report parsing for the duplicate regression gate.

The gate fails a PR when it adds genuinely NEW clones, so the parser is the
load-bearing part: a path that is not normalised to repo-relative form, or a
change that only touches already-known clones, must not be reported as new.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))

import detect_new_duplicates as dupes  # noqa: E402


def test_paths_are_normalised_to_repo_relative_forward_slashes():
    assert dupes._norm(".\\core\\main.py") == "core/main.py"
    assert dupes._norm("././gateway/main.py") == "gateway/main.py"
    assert dupes._norm("gateway/main.py") == "gateway/main.py"


def test_clone_from_json_reads_both_locations():
    clone = dupes.clone_from_json(
        {
            "format": "python",
            "lines": 12,
            "tokens": 80,
            "firstFile": {"name": "./a/one.py", "start": 1, "end": 12},
            "secondFile": {"name": "b\\two.py", "start": 4, "end": 15},
        },
        kind="duplication",
    )
    assert clone.file_a == "a/one.py"
    assert clone.file_b == "b/two.py"
    assert (clone.start_a, clone.end_a) == (1, 12)
    assert clone.kind == "duplication"
    assert clone.lines == 12


def test_missing_optional_fields_degrade_to_zero_not_crash():
    clone = dupes.clone_from_json(
        {"firstFile": {"name": "x.py"}, "secondFile": {"name": "y.py"}},
        kind="duplication",
    )
    assert clone.lines == 0 and clone.tokens == 0
    assert clone.format == "unknown"


def test_build_ignores_appends_registry_mirror_globs():
    """#990 Phase 3: mirror ignores now come from mirror_registry.json, not code."""
    globs = dupes.build_ignores().split(",")
    for mirror in ("browser/url_policy.py", "studio/**", "core/github/**", "scripts/ops/**"):
        assert mirror in globs, f"registry mirror {mirror} missing from build_ignores()"
    # technical ignores unchanged
    for tech in ("**/archive/**", "**/node_modules/**", "**/*.md", "tests/fixtures/**"):
        assert tech in globs


def test_build_ignores_fail_closed_on_unreadable_registry(tmp_path):
    """নীরবে মিরর-এক্সেমশন হারানো মানে গার্ড অন্ধ — fail-closed বাধ্যতামূলক।"""
    import pytest

    with pytest.raises(RuntimeError):
        dupes.build_ignores(tmp_path / "does-not-exist.json")


def test_build_ignores_is_driven_by_registry_entry(tmp_path):
    """প্রমাণ: registry entry সরালে ignore-ও চলে যায় — auto-build কাজ করছে।"""
    registry = {
        "schema": "mirror-registry/1",
        "entries": [
            {"id": "demo", "kind": "in-repo", "source_ssot": "a.py", "consumer": "demo/**",
             "sync_mechanism": "manual", "proving_test": "t.py", "reason": "r", "review_date": "2027-01-01"}
        ],
    }
    path = tmp_path / "mirror_registry.json"
    path.write_text(json.dumps(registry), encoding="utf-8")
    assert "demo/**" in dupes.build_ignores(path).split(",")

    registry["entries"] = []  # mirror decommissioned → glob disappears
    path.write_text(json.dumps(registry), encoding="utf-8")
    assert "demo/**" not in dupes.build_ignores(path).split(",")


def _committed_pair(root):
    # বাংলা মন্তব্য: আসল Git rename evidence; কোনো basename অনুমান নয়।
    import subprocess

    def git(*args):
        return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)

    git("init", "-q")
    git("config", "user.name", "Regression Test")
    git("config", "user.email", "test@example.invalid")
    for name in ("old.py", "peer.py"):
        (root / name).write_text("def original():\n    return 42\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "baseline")
    return git


@pytest.mark.parametrize("baseline_has_clone", [True, False])
def test_isolated_baseline_reads_git_confirmed_rename(tmp_path, monkeypatch, baseline_has_clone):
    git = _committed_pair(tmp_path)
    git("mv", "old.py", "moved.py")
    clone = dupes.Clone("exact", "python", 2, 10, "moved.py", 1, 2, "peer.py", 1, 2)
    calls = []

    def scanner(command, cwd):
        calls.append(command)
        # বাংলা মন্তব্য: scanner-এ বর্তমান নয়, base-এর আসল bytes-ই পৌঁছাতে হবে।
        assert (cwd / "moved.py").read_bytes() == git("show", "HEAD:old.py").stdout
        assert (cwd / "peer.py").read_bytes() == git("show", "HEAD:peer.py").stdout

    monkeypatch.setattr(dupes, "run_command", scanner)
    monkeypatch.setattr(dupes, "_load_clones", lambda *args: [clone] if baseline_has_clone else [])
    assert dupes._isolated_clone_exists(
        iso_parent=tmp_path, root=tmp_path, base_ref="HEAD", clone=clone,
        jscpd=["jscpd"], args=dupes.parse_args([]),
    ) is baseline_has_clone
    assert len(calls) == 1


def test_new_file_with_existing_basename_is_not_a_rename(tmp_path, monkeypatch):
    _committed_pair(tmp_path)
    nested = tmp_path / "new"
    nested.mkdir()
    (nested / "old.py").write_text("def original():\n    return 42\n", encoding="utf-8")
    clone = dupes.Clone("exact", "python", 2, 10, "new/old.py", 1, 2, "peer.py", 1, 2)
    calls = []
    monkeypatch.setattr(dupes, "run_command", lambda *args: calls.append(args))
    assert not dupes._isolated_clone_exists(
        iso_parent=tmp_path, root=tmp_path, base_ref="HEAD", clone=clone,
        jscpd=["jscpd"], args=dupes.parse_args([]),
    )
    assert calls == []


def test_report_directory_is_absolute_for_both_scanner_worktrees(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dupes, "_changed_files_against_base", lambda *args: {"source.py"})
    monkeypatch.setattr(dupes, "resolve_jscpd", lambda *args: ["jscpd"])
    monkeypatch.setattr(dupes, "_add_baseline_worktree", lambda *args: tmp_path / "base")
    monkeypatch.setattr(dupes, "_remove_baseline_worktree", lambda *args: None)
    outputs = []

    def scan(**kwargs):
        outputs.append(kwargs["output_dir"])
        return dupes.PassResult(kwargs["name"], [], [])

    monkeypatch.setattr(dupes, "run_pass", scan)
    assert dupes.main(["--report-dir", "reports"]) == 0
    assert outputs == [tmp_path / "reports", tmp_path / "reports"]
    assert (tmp_path / "reports/duplicate-regression-summary.json").is_file()
