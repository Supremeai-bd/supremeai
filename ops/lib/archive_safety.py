"""বাংলা: source/backup consumers-এর explicit regular-only archive boundary; stdlib মাত্র।"""
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath


def relative_archive_parts(name: str) -> tuple[str, ...]:
    """বাংলা: POSIX archive paths; Windows drive/backslash-ও portable escape হিসেবে reject।"""
    if not isinstance(name, str):
        raise ValueError("archive path must be text")
    path = PurePosixPath(name)
    parts = path.parts
    if (not parts or path.is_absolute() or ".." in parts or "\\" in name
            or "\x00" in name or any(":" in part for part in parts)):
        raise ValueError("unsafe relative archive path")
    return parts


def extract_regular_archive(
    archive: tarfile.TarFile, destination: Path, *, strip_root: bool = False,
    expected_root: str | None = None, private: bool = False,
) -> None:
    """বাংলা মন্তব্য (#1619/#1634): regular bytes/dirs মাত্র; validate → owned staging → publish।"""
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("snapshot output already exists")
    entries = {}
    for member in archive.getmembers():
        try:
            parts = relative_archive_parts(member.name)
        except ValueError as exc:
            raise tarfile.ExtractError("unsupported source archive member or path") from exc
        if (member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE)
                or member.issparse() or member.size < 0 or parts in entries):
            raise tarfile.ExtractError("unsupported source archive member or path")
        entries[parts] = member
    if not entries:
        raise tarfile.ExtractError("empty source archive")
    if strip_root and (len({parts[0] for parts in entries}) != 1 or any(
        len(parts) == 1 and not member.isdir() for parts, member in entries.items()
    )):
        raise tarfile.ExtractError("public snapshot must have one directory wrapper")
    if expected_root is not None and any(parts[0] != expected_root for parts in entries):
        raise tarfile.ExtractError("backup archive wrapper does not match backup id")
    # বাংলা মন্তব্য: file/dir conflict-ও bytes copy হওয়ার আগেই reject।
    for parts in entries:
        if any(parts[:index] in entries and not entries[parts[:index]].isdir()
               for index in range(1, len(parts))):
            raise tarfile.ExtractError("source archive file/directory conflict")

    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="source-unpack-", dir=destination.parent))
    try:
        for parts, member in entries.items():
            relative = parts[1:] if strip_root else parts
            if not relative:
                continue
            target = staging.joinpath(*relative)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise tarfile.ExtractError("source archive file content unavailable")
                with source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                # বাংলা মন্তব্য: source executable bit রাখি; uid/gid/setuid নয়।
                executable = bool(member.mode & 0o111)
                target.chmod((0o700 if executable else 0o600) if private else (0o755 if executable else 0o644))
        if private:
            # বাংলা: backup wrapper/উপdirectory-ও private; .env/config বিশ্বপাঠ্য নয়।
            for directory in staging.rglob("*"):
                if directory.is_dir():
                    directory.chmod(0o700)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError("snapshot output already exists")
        staging.rename(destination)
    finally:
        shutil.rmtree(staging, ignore_errors=True)

