"""Direct tests for scripts/lib/archive_safety.py — the archive trust boundary.

বাংলা মন্তব্য: এই ৮১-লাইনের security-critical লিবের আগে কোনো সরাসরি টেস্ট ছিল
না — লজিক শুধু backup manager-এর ইন্ডাইরেক্ট পথে চলতো। tar সীমানা চুক্তিগুলো
(path traversal, symlink/device reject, file/dir conflict, strip_root, private
permission) এখানে সরাসরি লক করা হলো — সব in-memory tar, ডিস্ক fixture ছাড়া।
"""

from __future__ import annotations

import io
import os
import sys
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from lib.archive_safety import extract_regular_archive, relative_archive_parts

# --------------------------------------------------------------------------- #
# Path validation contract
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name", ["a.txt", "dir/a.txt", "dir/sub/b.txt"])
def test_relative_archive_parts_accepts_safe_paths(name):
    assert relative_archive_parts(name)


@pytest.mark.parametrize(
    "name",
    [
        "/absolute/path.txt",       # বাংলা: absolute path নিষিদ্ধ
        "../escape.txt",             # traversal
        "a/../../escape.txt",        # nested traversal
        "back\\slash.txt",           # Windows backslash
        "C:/drive.txt",              # Windows drive (colon)
        "null\x00byte.txt",          # null byte
        "",                          # খালি
    ],
)
def test_relative_archive_parts_rejects_unsafe_paths(name):
    with pytest.raises(ValueError):
        relative_archive_parts(name)


def test_relative_archive_parts_rejects_non_text():
    with pytest.raises(ValueError):
        relative_archive_parts(b"bytes-not-text")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# tar construction helpers (in-memory)
# --------------------------------------------------------------------------- #

def _add_file(t: tarfile.TarFile, name: str, data: bytes = b"hello", mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.type = tarfile.REGTYPE
    info.mode = mode
    t.addfile(info, io.BytesIO(data))


def _add_dir(t: tarfile.TarFile, name: str) -> None:
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    info.mode = 0o755
    t.addfile(info)


def _open_tar(members) -> tarfile.TarFile:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for fn in members:
            fn(t)
    buf.seek(0)
    return tarfile.open(fileobj=buf, mode="r")


def _extract(tmp_path: Path, tar_obj, **kwargs) -> Path:
    dest = tmp_path / "out"
    extract_regular_archive(tar_obj, dest, **kwargs)
    return dest


# --------------------------------------------------------------------------- #
# Extraction contract
# --------------------------------------------------------------------------- #

def test_extract_happy_path_writes_regular_files(tmp_path):
    def build(t):
        _add_dir(t, "snap")
        _add_file(t, "snap/a.txt", b"alpha")
        _add_file(t, "snap/sub/b.txt", b"beta")
    dest = _extract(tmp_path, _open_tar([build]))
    assert (dest / "snap" / "a.txt").read_bytes() == b"alpha"
    assert (dest / "snap" / "sub" / "b.txt").read_bytes() == b"beta"


def test_extract_rejects_traversal_member(tmp_path):
    def build(t):
        _add_file(t, "../evil.txt", b"pwn")
    with pytest.raises(tarfile.ExtractError):
        _extract(tmp_path, _open_tar([build]))


def test_extract_rejects_symlink_member(tmp_path):
    def build(t):
        info = tarfile.TarInfo("link.txt")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        t.addfile(info)
    with pytest.raises(tarfile.ExtractError):
        _extract(tmp_path, _open_tar([build]))


def test_extract_rejects_device_member(tmp_path):
    def build(t):
        info = tarfile.TarInfo("dev/zero")
        info.type = tarfile.CHRTYPE
        t.addfile(info)
    with pytest.raises(tarfile.ExtractError):
        _extract(tmp_path, _open_tar([build]))


def test_extract_rejects_empty_archive(tmp_path):
    with pytest.raises(tarfile.ExtractError):
        _extract(tmp_path, _open_tar([]))


def test_extract_rejects_duplicate_member_path(tmp_path):
    def build(t):
        _add_file(t, "a.txt", b"one")
        _add_file(t, "a.txt", b"two")
    with pytest.raises(tarfile.ExtractError):
        _extract(tmp_path, _open_tar([build]))


def test_extract_rejects_file_dir_conflict(tmp_path):
    # বাংলা: 'a' আগে ফাইল, পরে 'a/b' ফাইলের ভেতরে — bytes copy-র আগেই reject।
    def build(t):
        _add_file(t, "a", b"file")
        _add_file(t, "a/b.txt", b"under-file")
    with pytest.raises(tarfile.ExtractError):
        _extract(tmp_path, _open_tar([build]))


def test_extract_existing_destination_is_fail_loud(tmp_path):
    def build(t):
        _add_file(t, "a.txt", b"x")
    tar_obj = _open_tar([build])
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(FileExistsError):
        extract_regular_archive(tar_obj, dest)


def test_extract_strip_root_requires_single_wrapper_dir(tmp_path):
    def bad(t):
        _add_file(t, "loose.txt", b"no wrapper")
    with pytest.raises(tarfile.ExtractError):
        _extract(tmp_path, _open_tar([bad]), strip_root=True)

    def good(t):
        _add_dir(t, "snap")
        _add_file(t, "snap/a.txt", b"inner")
    dest = _extract(tmp_path, _open_tar([good]), strip_root=True)
    assert (dest / "a.txt").read_bytes() == b"inner"
    assert not (dest / "snap").exists()


def test_extract_expected_root_mismatch_rejected(tmp_path):
    def build(t):
        _add_dir(t, "other-id")
        _add_file(t, "other-id/a.txt", b"x")
    with pytest.raises(tarfile.ExtractError):
        _extract(tmp_path, _open_tar([build]), expected_root="backup-42")


def test_extract_private_mode_tightens_permissions(tmp_path):
    def build(t):
        _add_dir(t, "snap")
        _add_file(t, "snap/secret.txt", b"sensitive", mode=0o644)

    if os.name != "nt":
        dest = _extract(tmp_path, _open_tar([build]), private=True)
        assert (dest / "snap" / "secret.txt").stat().st_mode & 0o777 == 0o600
        # বাংলা: private মোডে wrapper/উপ-ডিরেক্টরিও 0700 — .env/config বিশ্বপাঠ্য নয়।
        assert (dest / "snap").stat().st_mode & 0o777 == 0o700
        assert dest.stat().st_mode & 0o777 == 0o700
        return

    # বাংলা মন্তব্য: Windows NTFS-এ os.chmod POSIX group/other বিট সংরক্ষণ করে না (0o666 দেখায়),
    # তাই Windows-এ real os.chmod চালিয়ে কল করা মোডগুলো রেকর্ড করে যাচাই করা হচ্ছে।
    real_chmod = Path.chmod
    recorded: dict[Path, int] = {}

    def _record_chmod(self, mode, *args, **kwargs):
        recorded[self.resolve()] = mode
        return real_chmod(self, mode, *args, **kwargs)

    with patch.object(Path, "chmod", autospec=True, side_effect=_record_chmod):
        dest = _extract(tmp_path, _open_tar([build]), private=True)

    # বাংলা মন্তব্য: archive_safety staging ডিরেক্টরিতে chmod করে পরে destination-এ rename করে;
    # তাই relative path tail ('snap/secret.txt' ও 'snap') দিয়ে রেকর্ড করা মোড যাচাই করা হচ্ছে।
    assert any(p.parts[-2:] == ("snap", "secret.txt") and m == 0o600 for p, m in recorded.items())
    assert any(p.name == "snap" and m == 0o700 for p, m in recorded.items())
    assert dest.is_dir()


def test_extract_preserves_executable_bit(tmp_path):
    def build(t):
        _add_file(t, "run.sh", b"#!/bin/sh\necho hi\n", mode=0o755)
    dest = _extract(tmp_path, _open_tar([build]))
    assert os.access(dest / "run.sh", os.X_OK)
