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


def _pointer(payload: bytes) -> bytes:
    import hashlib
    return (f"version https://git-lfs.github.com/spec/v1\noid sha256:{hashlib.sha256(payload).hexdigest()}\nsize {len(payload)}\n").encode()


@pytest.mark.parametrize("direction", ["pull", "push"])
@pytest.mark.parametrize("dry", [False, True])
def test_unresolved_pointer_refused_before_any_copy_or_delete(tmp_path, captured, direction, dry):
    """বাংলা মন্তব্য: দুই দিকেই pointer ছড়ানো/false-green dry-run রুট থেকে বন্ধ।"""
    public, private = _repos(tmp_path)
    pms.sync("pull", private, public, allow_seed=True)
    source = public if direction == "pull" else private / pms.MIRROR_DIR
    source_repo = public if direction == "pull" else private
    (source / "icon.png").write_bytes(_pointer(b"original-png"))
    (source / "README.md").unlink()
    _commit_all(source_repo)
    destination = private / pms.MIRROR_DIR if direction == "pull" else public
    before = len(captured)
    with pytest.raises(pms.MirrorRefused, match="LFS"):
        pms.sync(direction, private, public, dry=dry)
    assert (destination / "README.md").read_text() == "pub\n"
    assert not (destination / "icon.png").exists()
    assert len(captured) == before


def test_pull_never_overwrites_verified_hydrated_binary_with_pointer(tmp_path, captured, capsys):
    public, private = _repos(tmp_path)
    binary = b"\x89PNG\r\n\x1a\noriginal-binary"
    (public / "icon.png").write_bytes(binary)
    _commit_all(public)
    pms.sync("pull", private, public, allow_seed=True)
    (public / "icon.png").write_bytes(_pointer(binary))
    _commit_all(public)
    before = len(captured)
    assert pms.sync("pull", private, public) == "in-sync"
    assert (private / pms.MIRROR_DIR / "icon.png").read_bytes() == binary
    assert len(captured) == before
    assert "::warning::" in capsys.readouterr().out
    # বাংলা মন্তব্য: pull-এর নিরাপদ preservation মানে public healthy নয়; check অবশ্যই nonzero।
    assert pms.main(["check", "--repo-dir", str(private), "--public-dir", str(public)]) == 2


@pytest.mark.parametrize("bad_destination", [b"different-binary", b"same-length--!!", None])
def test_pointer_does_not_authorize_unverified_destination(tmp_path, captured, bad_destination):
    public, private = _repos(tmp_path)
    pms.sync("pull", private, public, allow_seed=True)
    pointer = _pointer(b"expected-binary")
    (public / "icon.png").write_bytes(pointer)
    mirror = private / pms.MIRROR_DIR
    (mirror / "icon.png").write_bytes(pointer if bad_destination is None else bad_destination)
    _commit_all(public)
    _commit_all(private)
    with pytest.raises(pms.MirrorRefused, match="LFS"):
        pms.sync("pull", private, public)


def test_materialized_push_repairs_public_pointer_and_echo_is_noop(tmp_path, captured):
    public, private = _repos(tmp_path)
    binary = b"\x89PNG\r\n\x1a\nrecovered-binary"
    (public / "icon.png").write_bytes(_pointer(binary))
    _commit_all(public)
    mirror = private / pms.MIRROR_DIR
    mirror.mkdir()
    for rel in pms.tracked_files(public):
        src, dst = public / rel, mirror / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        dst.chmod(src.stat().st_mode)
    (mirror / "icon.png").write_bytes(binary)
    _commit_all(private)
    assert pms.sync("push", private, public) == "opened"
    assert (public / "icon.png").read_bytes() == binary
    assert pms.sync("pull", private, public) == "in-sync"
    assert pms.sync("push", private, public) == "in-sync"


def test_main_job_hydrates_lfs_and_transport_fix_triggers_repair_push():
    """বাংলা মন্তব্য: regression test বিদ্যমান unified job-এই hydration ও repair wiring pin করে।"""
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/unified-pipeline.yml").read_text()
    job = workflow.split("\n  public-mirror-sync:", 1)[1].split("\n  sync-cross-repo-patches:", 1)[0]
    assert "lfs: true" in job
    assert "scripts/ops/public_mirror_sync.py$" in job
    assert "tests/ci/test_public_mirror_sync.py$" in job
    assert "^\\.github/workflows/unified-pipeline\\.yml$" in job
    assert 'direction=push' in job
