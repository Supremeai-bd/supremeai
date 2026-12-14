"""Hermetic coverage for the read-only Public snapshot inventory."""
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/ops/public_snapshot_inventory.py"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout.strip()


def repo(tmp_path, name, files):
    root = tmp_path / name
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.invalid")
    git(root, "config", "user.name", "Test")
    for path, data in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data, encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "initial")
    return root


def run(core, public, *extra):
    return subprocess.run([sys.executable, str(SCRIPT), "--core-dir", str(core),
                           "--public-dir", str(public), *extra], capture_output=True, text=True)


def test_pinned_inventory_reports_conflicts_extras_and_separate_knowledge(tmp_path):
    core = repo(tmp_path, "core", {"public-mirror/same.txt": "same",
                                   "public-mirror/different.txt": "core",
                                   "public-mirror/extra.txt": "keep"})
    public = repo(tmp_path, "public", {"same.txt": "same", "different.txt": "public",
                                       "knowledge-share/a.json": "{}", "new.txt": "new"})
    before = git(core, "status", "--porcelain")
    result = run(core, public)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["counts"]["identical"] == 1
    assert report["counts"]["divergent"] == 1
    assert report["counts"]["public_only"] == 2
    assert report["counts"]["core_only"] == 1
    assert report["counts"]["knowledge_files"] == 1
    assert report["files"][1]["disposition"] == "review_required"
    assert git(core, "status", "--porcelain") == before


def test_old_revision_is_used_not_worktree(tmp_path):
    core = repo(tmp_path, "core", {"public-mirror/a": "first"})
    public = repo(tmp_path, "public", {"a": "first"})
    sha = git(public, "rev-parse", "HEAD")
    (public / "a").write_text("uncommitted")
    result = run(core, public, "--public-rev", sha)
    assert json.loads(result.stdout)["counts"]["identical"] == 1


def test_malformed_or_oversize_knowledge_flagged(tmp_path):
    core = repo(tmp_path, "core", {"x": "x"})
    public = repo(tmp_path, "public", {"knowledge-share/nested/a.json": "{}",
                                       "knowledge-share/large.json": "x" * 64_001})
    report = json.loads(run(core, public).stdout)
    flags = {r["source"]: r["flags"] for r in report["files"]}
    assert "knowledge_not_flat_json" in flags["knowledge-share/nested/a.json"]
    assert "knowledge_size_unverified_or_over_limit" in flags["knowledge-share/large.json"]


def test_parent_file_conflict_and_invalid_revision(tmp_path):
    core = repo(tmp_path, "core", {"public-mirror/dir": "block"})
    public = repo(tmp_path, "public", {"dir/file": "value"})
    report = json.loads(run(core, public).stdout)
    assert "core_parent_is_file" in report["files"][0]["flags"]
    assert run(core, public, "--public-rev", "does-not-exist").returncode == 2


def test_symlink_and_executable_knowledge_are_flagged(tmp_path):
    core = repo(tmp_path, "core", {"x": "x"})
    public = repo(tmp_path, "public", {"knowledge-share/executable.json": "{}"})
    (public / "knowledge-share/executable.json").chmod(0o755)
    (public / "knowledge-share/link.json").symlink_to("executable.json")
    git(public, "add", ".")
    git(public, "commit", "-qm", "unsafe modes")
    report = json.loads(run(core, public).stdout)
    flags = {r["source"]: r["flags"] for r in report["files"]}
    assert "knowledge_not_regular_nonexecutable" in flags["knowledge-share/executable.json"]
    assert "knowledge_not_regular_nonexecutable" in flags["knowledge-share/link.json"]
    assert "unsupported_git_type_or_mode" in flags["knowledge-share/link.json"]
