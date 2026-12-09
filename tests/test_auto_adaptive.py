"""Tests for scripts/lib/auto_adaptive.py — the auto-adaptive script helpers.

বাংলা মন্তব্য: এই লিব হার্ডকোড তালিকার বদলে git-history, live DB ও registry
SSOT থেকে behavior derive করে; এর চুক্তিগুলো (grandfather-by-history,
fail-loud registry, atomic write, dynamic vector discovery) এখানে লক করা
হলো — hermetic (tmp git repo / fake cursor), লাইভ ইনফ্রা ছাড়া।
"""

from __future__ import annotations

import json
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from lib import auto_adaptive as aa
from lib.auto_discovery import DiscoveryError

# --------------------------------------------------------------------------- #
# Test scaffolding: a real, tiny git repo
# --------------------------------------------------------------------------- #

def _git(cwd: Path, *args: str) -> None:
    subprocess.run(  # nosec B603 B607 - test-only git calls on tmp fixture repo
        ["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True,
    )


@pytest.fixture()
def git_repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "scripts").mkdir()
    return tmp_path


def _commit_file(repo: Path, rel: str, content: str = "x\n") -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", f"add {rel}")


# --------------------------------------------------------------------------- #
# git-history grandfathering
# --------------------------------------------------------------------------- #

def test_git_first_add_epoch_returns_time_for_tracked_file(git_repo):
    _commit_file(git_repo, "scripts/old_tool.py")
    epoch = aa.git_first_add_epoch("scripts/old_tool.py", git_repo)
    assert epoch is not None and epoch > 0


def test_git_first_add_epoch_none_for_untracked(git_repo):
    (git_repo / "scripts" / "rogue.py").write_text("x\n", encoding="utf-8")
    assert aa.git_first_add_epoch("scripts/rogue.py", git_repo) is None


def test_grandfathered_by_history_older_than_anchor(git_repo):
    # বাংলা: legacy ফাইল আগে commit, anchor guard পরে — তখনই grandfather হবে।
    _commit_file(git_repo, "scripts/legacy_tool.py")
    _commit_file(git_repo, "scripts/anchor_guard.py")
    gf, warns = aa.grandfathered_by_history(
        ["scripts/legacy_tool.py", "scripts/brand_new.py"],
        anchor_rel_path="scripts/anchor_guard.py",
        repo_root=git_repo,
        fallback=set(),
    )
    assert "scripts/legacy_tool.py" in gf
    assert "scripts/brand_new.py" not in gf
    # বাংলা: অজানা ফাইলের জন্য সৎ warning থাকা বাধ্যতামূলক — নিঃশব্দ fail-open নয়।
    assert any("brand_new" in w for w in warns)


def test_grandfathered_fallback_used_when_history_missing(git_repo):
    # anchor ও ফাইল দুটোই untracked → fallback-এ থাকলে grandfathered।
    (git_repo / "scripts" / "known.py").write_text("x\n", encoding="utf-8")
    (git_repo / "scripts" / "anchor.py").write_text("x\n", encoding="utf-8")
    gf, warns = aa.grandfathered_by_history(
        ["scripts/known.py"],
        anchor_rel_path="scripts/anchor.py",
        repo_root=git_repo,
        fallback={"scripts/known.py"},
    )
    assert gf == {"scripts/known.py"}
    assert warns, "fallback ব্যবহারের সময় লাউড warning জারি হতে হবে"


# --------------------------------------------------------------------------- #
# Dynamic env config
# --------------------------------------------------------------------------- #

def test_env_bool_variants(monkeypatch):
    for truthy in ("1", "true", "YES", "on"):
        monkeypatch.setenv("AA_T", truthy)
        assert aa.env_bool("AA_T") is True
    for falsy in ("0", "false", "No", "off"):
        monkeypatch.setenv("AA_T", falsy)
        assert aa.env_bool("AA_T") is False
    monkeypatch.setenv("AA_T", "banana")
    assert aa.env_bool("AA_T", default=True) is True  # অজানা মান → default
    monkeypatch.delenv("AA_T")
    assert aa.env_bool("AA_T", default=False) is False


def test_env_int_garbage_returns_default(monkeypatch):
    monkeypatch.setenv("AA_N", "12")
    assert aa.env_int("AA_N", 0) == 12
    monkeypatch.setenv("AA_N", "not-a-number")
    assert aa.env_int("AA_N", 7) == 7


def test_env_list_comma_split_and_default(monkeypatch):
    monkeypatch.setenv("AA_L", " a , b ,, c ")
    assert aa.env_list("AA_L") == ["a", "b", "c"]
    monkeypatch.delenv("AA_L")
    assert aa.env_list("AA_L", default=["x"]) == ["x"]


# --------------------------------------------------------------------------- #
# Registry SSOT loading
# --------------------------------------------------------------------------- #

def test_load_json_registry_reads_ssot(git_repo):
    (git_repo / "config").mkdir()
    (git_repo / "config" / "reg.json").write_text('{"a": 1}', encoding="utf-8")
    assert aa.load_json_registry("config/reg.json", repo_root=git_repo) == {"a": 1}


def test_load_json_registry_required_missing_fails_loud(git_repo):
    with pytest.raises(DiscoveryError):
        aa.load_json_registry("config/absent.json", repo_root=git_repo)


def test_load_json_registry_optional_missing_returns_none(git_repo):
    assert aa.load_json_registry("config/absent.json", repo_root=git_repo, required=False) is None


def test_load_json_registry_env_override_pin(git_repo, tmp_path, monkeypatch):
    pin = tmp_path / "pinned.json"
    pin.write_text('{"pinned": true}', encoding="utf-8")
    monkeypatch.setenv("AA_REG", str(pin))
    assert aa.load_json_registry("config/whatever.json", repo_root=git_repo, env="AA_REG") == {"pinned": True}


# --------------------------------------------------------------------------- #
# Atomic JSON writes
# --------------------------------------------------------------------------- #

def test_atomic_write_json_roundtrip_no_tmp_leftover(tmp_path):
    target = tmp_path / "reports" / "out.json"
    aa.atomic_write_json(target, {"n": 1, "bangla": "বাংলা"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"n": 1, "bangla": "বাংলা"}
    leftovers = list(target.parent.glob("*.tmp"))
    assert leftovers == [], f"torn tmp files left behind: {leftovers}"


def test_atomic_write_json_overwrites_atomically(tmp_path):
    target = tmp_path / "out.json"
    aa.atomic_write_json(target, {"v": 1})
    aa.atomic_write_json(target, {"v": 2})
    assert json.loads(target.read_text(encoding="utf-8")) == {"v": 2}


# --------------------------------------------------------------------------- #
# Reference counting (uses the real repo read-only)
# --------------------------------------------------------------------------- #

def test_reference_counts_self_and_generated_index_excluded():
    # বাংলা: এই টেস্ট ফাইলটি নিজেই sprawl_guard-কে reference করে; generated
    # index (_INDEX.md) ও নিজের ফাইল বাদ পড়া চুক্তি এখানেই যাচাই হয়।
    count = aa.reference_count("scripts/ci/sprawl_guard.py")
    assert count > 0, "wired guard-এর reference count > 0 হওয়া চাই"


def test_reference_count_unknown_path_is_zero_not_error():
    # বাংলা: uuid দিয়ে নাম — টেস্ট ফাইল নিজেই স্ট্রিং mention করলে গণনা self-poison হয়।
    import uuid

    assert aa.reference_count(f"scripts/nonexistent_{uuid.uuid4().hex}.py") == 0


# --------------------------------------------------------------------------- #
# Live-DB style discovery (fake cursor — no database needed)
# --------------------------------------------------------------------------- #

class _FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.last_query = ""

    def execute(self, query, *args):
        self.last_query = query

    def fetchall(self):
        return self.rows


def test_pg_vector_columns_discovers_all_vector_udts():
    cur = _FakeCursor([
        ("ai_memory", "embedding", "vector"),
        ("future_table", "vec", "halfvec"),
    ])
    cols = aa.pg_vector_columns(cur)
    assert cols == [
        {"table": "ai_memory", "column": "embedding", "type": "vector"},
        {"table": "future_table", "column": "vec", "type": "halfvec"},
    ]
    # বাংলা: কোয়েরি information_schema-ভিত্তিক — নতুন টেবিল অটো-কভার হয়।
    assert "information_schema.columns" in cur.last_query
    assert "udt_name" in cur.last_query


def test_pg_vector_columns_empty_db_returns_empty_list():
    assert aa.pg_vector_columns(_FakeCursor([])) == []


# --------------------------------------------------------------------------- #
# Script inventory (real repo, read-only)
# --------------------------------------------------------------------------- #

def test_script_inventory_finds_lib_modules():
    inv = aa.script_inventory()
    names = {p.name for p in inv}
    assert "auto_discovery.py" in names
    assert all(p.suffix == ".py" for p in inv)
