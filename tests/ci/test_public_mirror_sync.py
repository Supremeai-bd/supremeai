"""Bi-directional public-mirror sync — exact tracked-tree mirror, loop-free echo, safety rails."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "ops"))
import public_mirror_sync as pms


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit_all(repo: Path) -> None:
    _git(repo, "add", "-A", "-f")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c", "--allow-empty")


def _repos(tmp_path: Path) -> tuple[Path, Path]:
    public, private = tmp_path / "public", tmp_path / "private"
    for repo in (public, private):
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")
    (public / "src").mkdir()
    (public / "src" / "app.ts").write_text("export const a = 1;\n")
    (public / "run.sh").write_text("#!/bin/sh\n")
    (public / "run.sh").chmod(0o755)
    (public / "README.md").write_text("pub\n")
    _commit_all(public)
    (private / "core.py").write_text("x = 1\n")
    _commit_all(private)
    return public, private


@pytest.fixture
def captured(monkeypatch):
    calls: list[dict] = []

    def fake(repo, pathspec, branch, target, title, body, dry):
        calls.append({"repo": repo, "branch": branch, "target": target, "title": title})
        _commit_all(repo)  # emulate the merged PR so the next round sees the new tree
        return "opened"

    monkeypatch.setattr(pms, "commit_and_pr", fake)
    return calls


def test_pull_requires_explicit_seed_then_mirrors_exactly(tmp_path, captured):
    public, private = _repos(tmp_path)
    assert pms.sync("pull", private, public).startswith("skipped")
    assert pms.sync("pull", private, public, allow_seed=True, source_sha="abc") == "opened"
    mirror = private / pms.MIRROR_DIR
    assert (mirror / "src" / "app.ts").read_text() == "export const a = 1;\n"
    assert (mirror / "run.sh").stat().st_mode & 0o111
    assert captured[0]["branch"] == "mirror/public-to-private" and pms.SKIP_TAG in captured[0]["title"]
    assert pms.sync("pull", private, public) == "in-sync"
    assert pms.sync("push", private, public) == "in-sync"  # echo after merge is a no-op


def test_private_edit_and_delete_flow_to_public_then_echo_is_noop(tmp_path, captured):
    public, private = _repos(tmp_path)
    pms.sync("pull", private, public, allow_seed=True)
    mirror = private / pms.MIRROR_DIR
    (mirror / "src" / "app.ts").write_text("export const a = 2;\n")
    (mirror / "README.md").unlink()
    _commit_all(private)
    assert pms.sync("push", private, public) == "opened"
    assert (public / "src" / "app.ts").read_text() == "export const a = 2;\n"
    assert not (public / "README.md").exists()
    assert captured[-1]["target"] == pms.PUBLIC_REPO
    assert pms.sync("pull", private, public) == "in-sync"


def test_push_refuses_when_mirror_missing_and_on_mass_delete(tmp_path, captured):
    public, private = _repos(tmp_path)
    with pytest.raises(pms.MirrorRefused):
        pms.sync("push", private, public)
    pms.sync("pull", private, public, allow_seed=True)
    mirror = private / pms.MIRROR_DIR
    for rel in ("src/app.ts", "run.sh"):
        (mirror / rel).unlink()
    _commit_all(private)
    with pytest.raises(pms.MirrorRefused):
        pms.sync("push", private, public)
    assert (public / "run.sh").exists()


def test_untracked_junk_is_never_mirrored_and_check_reports_drift(tmp_path, captured):
    public, private = _repos(tmp_path)
    pms.sync("pull", private, public, allow_seed=True)
    (public / "node_modules").mkdir()
    (public / "node_modules" / "junk.js").write_text("x")
    assert pms.main(["check", "--repo-dir", str(private), "--public-dir", str(public)]) == 0
    (public / "README.md").write_text("changed\n")
    _commit_all(public)
    assert pms.main(["check", "--repo-dir", str(private), "--public-dir", str(public)]) == 1
    assert not (private / pms.MIRROR_DIR / "node_modules").exists()


def test_unseeded_pull_skip_is_a_visible_warning_not_silent(tmp_path, captured, capsys):
    """#1371: public-mirror/ সিড না থাকলে প্রতিটি pull নীরব no-op ছিল — এখন ::warning:: annotation।"""
    public, private = _repos(tmp_path)
    assert pms.main(["pull", "--repo-dir", str(private), "--public-dir", str(public)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("::warning::mirror pull: skipped") and "not seeded" in out
    assert captured == []  # সিড ছাড়া কোনো PR নয়
