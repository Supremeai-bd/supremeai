"""Clone-report parsing for the duplicate regression gate.

The gate fails a PR when it adds genuinely NEW clones, so the parser is the
load-bearing part: a path that is not normalised to repo-relative form, or a
change that only touches already-known clones, must not be reported as new.
"""

from __future__ import annotations

import io
import json
import sys
import tarfile
import urllib.error
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "ops" / "ci"))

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
    # 2026-12-28: the #2567 reorg moved the registry's consumer paths to
    # apps/browser/url_policy.py and scripts/ops/** — the pre-reorg literals
    # went stale and the test has been red on main. build_ignores() emits
    # exactly the registry consumer paths; assert the registry SSOT as-is.
    for mirror in ("apps/browser/url_policy.py", "scripts/ops/**"):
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


def test_isolated_baseline_reads_git_confirmed_rename(tmp_path, monkeypatch):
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
    for baseline_has_clone in (True, False):
        monkeypatch.setattr(dupes, "_load_clones", lambda *args, _has=baseline_has_clone: [clone] if _has else [])  # বাংলা মন্তব্য: B023 — default-arg binding
        assert dupes._isolated_clone_exists(
            iso_parent=tmp_path, root=tmp_path, base_ref="HEAD", clone=clone,
            jscpd=["jscpd"], args=dupes.parse_args([]),
        ) is baseline_has_clone
    assert len(calls) == 2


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


# বাংলা মন্তব্য (#1615): archive bytes ও reported SHA একই resolved identity-র।
def _public_snapshot_tarball():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        content = b"resolved snapshot fixture\n"
        member = tarfile.TarInfo("fixture-revision/src/safe.txt")
        member.size = len(content)
        archive.addfile(member, io.BytesIO(content))
    return buffer.getvalue()


@pytest.mark.parametrize("ref", ["", "release/topic", "refs/tags/v1.2.3", "a" * 40, "feature/a?#"])
def test_public_snapshot_honors_ref_and_downloads_resolved_commit(tmp_path, monkeypatch, ref):
    from urllib.parse import quote

    sha = "0123456789abcdef" * 2 + "01234567"
    repo = "fixture/repo"
    api = "https://api.github.com/repos/" + repo
    selected = ref or "default/topic"
    lookups, downloads = [], []

    def metadata(url):
        lookups.append(url)
        if url == api:
            return {"default_branch": "default/topic"}
        assert url == api + "/commits/" + quote(selected, safe="")
        return {"sha": sha}

    def download(url, **kwargs):
        downloads.append(url)
        # বাংলা মন্তব্য: branch metadata lookup-এর পরে branch নড়লেও URL অপরিবর্তনীয়।
        assert url == f"https://codeload.github.com/{repo}/tar.gz/{sha}"
        return io.BytesIO(_public_snapshot_tarball())

    monkeypatch.setattr(dupes, "_get_json", metadata)
    monkeypatch.setattr(dupes.urllib.request, "urlopen", download)
    returned_sha, tree = dupes.fetch_public_snapshot(repo, ref, tmp_path)
    assert returned_sha == sha
    assert tree == tmp_path / "scan/public"
    assert (tree / "src/safe.txt").read_bytes() == b"resolved snapshot fixture\n"
    assert sorted(p.name for p in tree.iterdir()) == ["src"]
    assert downloads == [f"https://codeload.github.com/{repo}/tar.gz/{sha}"]
    assert lookups == ([api] if not ref else []) + [api + "/commits/" + quote(selected, safe="")]
    assert not (tmp_path / "public-src.tar.gz").exists()


@pytest.mark.parametrize("sha", [None, "", "a" * 7, "a" * 39, "a" * 41, "z" * 40, 123, ["a" * 40]])
def test_public_snapshot_rejects_invalid_sha_before_download(tmp_path, monkeypatch, sha):
    from unittest.mock import Mock

    monkeypatch.setattr(dupes, "_get_json", lambda url: {"default_branch": "main", "sha": sha})
    download = Mock(side_effect=AssertionError("invalid metadata must not reach archive download"))
    monkeypatch.setattr(dupes.urllib.request, "urlopen", download)
    with pytest.raises(RuntimeError, match="commit SHA"):
        dupes.fetch_public_snapshot("fixture/repo", "main", tmp_path)
    download.assert_not_called()
    assert not (tmp_path / "scan").exists()


def test_public_snapshot_ref_lookup_failure_never_falls_back_to_default_branch(tmp_path, monkeypatch):
    from unittest.mock import Mock

    lookups = []
    error = urllib.error.HTTPError("https://api.github.com/fixture", 404, "fixture ref missing", {}, None)

    def metadata(url):
        lookups.append(url)
        if url.endswith("/commits/missing%2Fref"):
            raise error
        return {"default_branch": "main", "sha": "b" * 40}

    monkeypatch.setattr(dupes, "_get_json", metadata)
    download = Mock(side_effect=AssertionError("failed ref must not download another branch"))
    monkeypatch.setattr(dupes.urllib.request, "urlopen", download)
    with pytest.raises(urllib.error.HTTPError) as caught:
        dupes.fetch_public_snapshot("fixture/repo", "missing/ref", tmp_path)
    assert caught.value is error
    assert len(lookups) == 1
    download.assert_not_called()


@pytest.mark.parametrize("metadata", [None, [], "invalid metadata", {"sha": None}])
def test_public_snapshot_rejects_malformed_commit_response(tmp_path, monkeypatch, metadata):
    from unittest.mock import Mock

    monkeypatch.setattr(dupes, "_get_json", lambda url: metadata)
    download = Mock(side_effect=AssertionError("malformed metadata must not download"))
    monkeypatch.setattr(dupes.urllib.request, "urlopen", download)
    with pytest.raises(RuntimeError, match="commit SHA"):
        dupes.fetch_public_snapshot("fixture/repo", "main", tmp_path)
    download.assert_not_called()


def test_cross_repo_report_sha_matches_actual_snapshot_download(tmp_path, monkeypatch):
    sha = "b" * 40
    downloads = []
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(dupes, "_get_json", lambda url: {"sha": sha})

    def download(url, **kwargs):
        downloads.append(url)
        assert url.endswith("/tar.gz/" + sha)
        return io.BytesIO(_public_snapshot_tarball())

    def scanner(scan_root, *args):
        assert (scan_root / "public/src/safe.txt").read_bytes() == b"resolved snapshot fixture\n"
        return []

    monkeypatch.setattr(dupes.urllib.request, "urlopen", download)
    monkeypatch.setattr(dupes, "snapshot_private", lambda *args: None)
    monkeypatch.setattr(dupes, "run_jscpd", scanner)
    reports = tmp_path / "reports"
    assert dupes.main([
        "--scope", "cross-repo", "--public-ref", "release/topic", "--report-dir", str(reports),
        "--baseline", str(tmp_path / "no-baseline.json"), "--allowlist", str(tmp_path / "no-allowlist.json"),
        "--max-new", "0",
    ]) == 0
    report = json.loads((reports / "cross-repo-clone-summary.json").read_text())
    assert report["public_head_sha"] == sha
    assert len(downloads) == 1 and downloads[0].endswith("/tar.gz/" + report["public_head_sha"])


@pytest.mark.parametrize("metadata", [None, [], "invalid metadata"])
def test_public_snapshot_rejects_malformed_default_branch_response(tmp_path, monkeypatch, metadata):
    from unittest.mock import Mock

    monkeypatch.setattr(dupes, "_get_json", lambda url: metadata)
    download = Mock(side_effect=AssertionError("malformed metadata must not download"))
    monkeypatch.setattr(dupes.urllib.request, "urlopen", download)
    with pytest.raises(RuntimeError, match="default branch metadata"):
        dupes.fetch_public_snapshot("fixture/repo", "", tmp_path)
    download.assert_not_called()


@pytest.mark.parametrize("strict", [False, True])
def test_cross_repo_invalid_snapshot_retains_online_failure_policy(tmp_path, monkeypatch, capsys, strict):
    from unittest.mock import Mock

    monkeypatch.setattr(dupes, "_get_json", lambda url: {"sha": "not-a-commit"})
    download = Mock(side_effect=AssertionError("invalid snapshot must not download"))
    monkeypatch.setattr(dupes.urllib.request, "urlopen", download)
    args = [
        "--scope", "cross-repo", "--public-ref", "release", "--report-dir", str(tmp_path / "reports"),
        "--baseline", str(tmp_path / "no-baseline.json"), "--allowlist", str(tmp_path / "no-allowlist.json"),
    ] + (["--no-online-skip"] if strict else [])
    assert dupes.main(args) == (1 if strict else 0)
    assert "SKIPPED" in capsys.readouterr().out
    assert not (tmp_path / "reports/cross-repo-clone-summary.json").exists()
    download.assert_not_called()


# বাংলা মন্তব্য (#1619): inert archive data; পুরনো unsafe API পরীক্ষায় নিষিদ্ধ।
def _source_archive(entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, kind, content in entries:
            member = tarfile.TarInfo(name)
            member.type = kind
            member.mode = 0o7777
            member.linkname = "safe.txt" if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE) else ""
            member.size = len(content) if kind in (tarfile.REGTYPE, tarfile.AREGTYPE) else 0
            archive.addfile(member, io.BytesIO(content) if member.size else None)
    buffer.seek(0)
    return tarfile.open(fileobj=buffer, mode="r:")


def test_source_archive_preserves_bytes_layout_and_executable_bit(tmp_path):
    entries = [("repo/", tarfile.DIRTYPE, b""), ("repo/src/tool.sh", tarfile.REGTYPE, b"fixture\n")]
    destination = tmp_path / "snapshot"
    with _source_archive(entries) as archive:
        dupes._extract_source_snapshot(archive, destination, strip_root=True)
    assert (destination / "src/tool.sh").read_bytes() == b"fixture\n"
    assert (destination / "src/tool.sh").stat().st_mode & 0o7777 == 0o755
    assert sorted(p.name for p in tmp_path.iterdir()) == ["snapshot"]


@pytest.mark.parametrize("name", ["../escaped.txt", "root/../../escaped.txt", "/escaped.txt", "C:/escaped.txt",
                                 "root/C:/escaped.txt", "root\\escaped.txt"])
def test_source_archive_rejects_nonportable_paths_before_file_writes(tmp_path, monkeypatch, name):
    from unittest.mock import Mock

    destination = tmp_path / "snapshot"
    with _source_archive([("root/safe.txt", tarfile.REGTYPE, b"safe"), (name, tarfile.REGTYPE, b"inert")]) as archive:
        extract = Mock(side_effect=AssertionError("invalid archive must fail before reading file content"))
        monkeypatch.setattr(archive, "extractfile", extract)
        with pytest.raises(tarfile.TarError):
            dupes._extract_source_snapshot(archive, destination, strip_root=True)
        extract.assert_not_called()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE,
                                 tarfile.BLKTYPE, tarfile.CONTTYPE])
def test_source_archive_rejects_links_and_special_members(tmp_path, kind):
    with _source_archive([("root/special", kind, b"inert")]) as archive:
        with pytest.raises(tarfile.TarError):
            dupes._extract_source_snapshot(archive, tmp_path / "snapshot", strip_root=True)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("names", [["a/one.txt", "b/two.txt"], ["one.txt"], [], ["repo/same.txt", "repo/./same.txt"]])
def test_source_archive_rejects_invalid_public_layouts(tmp_path, names):
    with _source_archive([(name, tarfile.REGTYPE, b"inert") for name in names]) as archive:
        with pytest.raises(tarfile.TarError):
            dupes._extract_source_snapshot(archive, tmp_path / "snapshot", strip_root=True)
    assert list(tmp_path.iterdir()) == []


def test_source_archive_failed_copy_never_publishes_partial_tree(tmp_path, monkeypatch):
    def broken_copy(source, output):
        output.write(b"partial")
        raise OSError("fixture disk error")

    monkeypatch.setattr(dupes.shutil, "copyfileobj", broken_copy)
    with _source_archive([("safe.txt", tarfile.REGTYPE, b"fixture")]) as archive:
        with pytest.raises(OSError, match="fixture disk error"):
            dupes._extract_source_snapshot(archive, tmp_path / "snapshot")
    assert list(tmp_path.iterdir()) == []


def test_source_archive_does_not_overwrite_existing_output(tmp_path):
    destination = tmp_path / "snapshot"
    destination.mkdir()
    (destination / "safe.txt").write_bytes(b"existing")
    with _source_archive([("safe.txt", tarfile.REGTYPE, b"replacement")]) as archive:
        with pytest.raises((FileExistsError, RuntimeError)):
            dupes._extract_source_snapshot(archive, destination)
    assert (destination / "safe.txt").read_bytes() == b"existing"


def test_source_archive_rejects_file_directory_conflict_without_partial_output(tmp_path):
    with _source_archive([("a", tarfile.REGTYPE, b"file"), ("a/b", tarfile.REGTYPE, b"child")]) as archive:
        with pytest.raises((tarfile.TarError, OSError)):
            dupes._extract_source_snapshot(archive, tmp_path / "snapshot")
    assert list(tmp_path.iterdir()) == []


def test_snapshot_callers_do_not_use_unfiltered_tar_extraction(tmp_path, monkeypatch):
    from unittest.mock import Mock

    unsafe = Mock(side_effect=AssertionError("snapshot consumer must not call extractall"))
    monkeypatch.setattr(tarfile.TarFile, "extractall", unsafe)
    monkeypatch.setattr(dupes, "_get_json", lambda url: {"sha": "a" * 40})
    monkeypatch.setattr(dupes.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(_public_snapshot_tarball()))
    public_work = tmp_path / "public-work"
    public_work.mkdir()
    _, public = dupes.fetch_public_snapshot("fixture/repo", "main", public_work)
    assert (public / "src/safe.txt").is_file()

    repo = tmp_path / "repo"
    repo.mkdir()
    _committed_pair(repo)
    private_work = tmp_path / "private-work"
    private_work.mkdir()
    private = dupes.snapshot_private(repo, private_work)
    assert (private / "old.py").read_bytes() == (repo / "old.py").read_bytes()
    assert not (private_work / "main-src.tar").exists()
    unsafe.assert_not_called()


def test_source_archive_normalizes_nonexecutable_permissions(tmp_path):
    with _source_archive([("safe.txt", tarfile.REGTYPE, b"fixture")]) as archive:
        archive.getmember("safe.txt").mode = 0o6666
        dupes._extract_source_snapshot(archive, tmp_path / "snapshot")
    assert (tmp_path / "snapshot/safe.txt").stat().st_mode & 0o7777 == 0o644


def test_source_archive_does_not_follow_existing_output_symlink(tmp_path):
    destination = tmp_path / "snapshot"
    destination.symlink_to(tmp_path / "absent-output", target_is_directory=True)
    with _source_archive([("safe.txt", tarfile.REGTYPE, b"fixture")]) as archive:
        with pytest.raises(FileExistsError):
            dupes._extract_source_snapshot(archive, destination)
    assert destination.is_symlink()
    assert not (tmp_path / "absent-output").exists()


def test_source_archive_truncated_body_leaves_no_published_tree(tmp_path):
    member = tarfile.TarInfo("safe.txt")
    member.size = 1024
    payload = member.tobuf() + b"inert"
    with pytest.raises(tarfile.TarError):
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as archive:
            dupes._extract_source_snapshot(archive, tmp_path / "snapshot")
    assert list(tmp_path.iterdir()) == []


def test_public_invalid_archive_removes_download_and_partial_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(dupes, "_get_json", lambda url: {"sha": "a" * 40})
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        member = tarfile.TarInfo("root/link")
        member.type = tarfile.SYMTYPE
        member.linkname = "safe.txt"
        archive.addfile(member)
    monkeypatch.setattr(dupes.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(buffer.getvalue()))
    with pytest.raises(tarfile.TarError):
        dupes.fetch_public_snapshot("fixture/repo", "main", tmp_path)
    assert not (tmp_path / "public-src.tar.gz").exists()
    assert not (tmp_path / "scan/public").exists()
    assert not list(tmp_path.glob("scan/source-unpack-*"))


def test_public_failed_download_removes_partial_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(dupes, "_get_json", lambda url: {"sha": "a" * 40})
    monkeypatch.setattr(dupes.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"inert"))

    def broken_download(source, output):
        output.write(b"partial")
        raise OSError("fixture download interrupted")

    monkeypatch.setattr(dupes.shutil, "copyfileobj", broken_download)
    with pytest.raises(OSError, match="fixture download interrupted"):
        dupes.fetch_public_snapshot("fixture/repo", "main", tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("attribute,value", [("sparse", [(0, 1)]), ("size", -1)])
def test_source_archive_rejects_sparse_or_invalid_size_metadata(tmp_path, attribute, value):
    with _source_archive([("safe.txt", tarfile.REGTYPE, b"fixture")]) as archive:
        setattr(archive.getmember("safe.txt"), attribute, value)
        with pytest.raises(tarfile.TarError):
            dupes._extract_source_snapshot(archive, tmp_path / "snapshot")
    assert list(tmp_path.iterdir()) == []
