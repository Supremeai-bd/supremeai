"""git bundle → TelDrive backup and the backup-gated, admin-only squash."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "ops"))
import git_history_backup as ghb


def _repo(tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
    for i in range(3):
        (work / "f.txt").write_text(str(i))
        subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(work), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", f"c{i}"], check=True
        )
    subprocess.run(["git", "-C", str(work), "push", "-q", "origin", "HEAD:main"], check=True, capture_output=True)
    return work


def test_backup_bundles_full_history_and_uploads(tmp_path):
    work = _repo(tmp_path)
    uploaded: list[str] = []
    receipt = ghb.backup(work, "demo", uploader=lambda p, cap: uploaded.append(Path(p).name) or [{"message_id": 1, "sha256": "x"}])
    assert receipt["commits"] == 3 and uploaded == [receipt["bundle"]]


def test_squash_without_push_only_prints_plan(tmp_path, monkeypatch):
    work = _repo(tmp_path)
    for var in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(var, "admin")
    for var in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(var, "admin@example.com")
    head = ghb.git(work, "rev-parse", "origin/main")
    monkeypatch.setattr(ghb, "backup", lambda *_a, **_k: {"bundle": "b", "receipts": [{"message_id": 7, "sha256": "s"}]})
    assert ghb.squash(work, "demo", "main", "origin", push=False, confirmed=False) == 0
    assert ghb.git(work, "rev-parse", "origin/main") == head
    assert ghb.squash(work, "demo", "main", "origin", push=True, confirmed=False) == 2


def test_squash_refuses_when_backup_not_confirmed(tmp_path, monkeypatch):
    work = _repo(tmp_path)
    monkeypatch.setattr(ghb, "backup", lambda *_a, **_k: {"bundle": "b", "receipts": []})
    assert ghb.squash(work, "demo", "main", "origin", push=True, confirmed=True) == 1


def test_weekday_gate_skips(monkeypatch, tmp_path, capsys):
    import datetime as dt

    class Fixed(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2026, 12, 2, tzinfo=tz)  # Wednesday

    monkeypatch.setattr(ghb, "datetime", Fixed)
    assert ghb.main(["backup", "--repo-dir", str(tmp_path), "--weekday", "7"]) == 0
    assert "skipping" in capsys.readouterr().out
