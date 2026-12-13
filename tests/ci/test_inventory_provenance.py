"""বাংলা: `scripts/ci/inventory_provenance.py`-এর চুক্তি — best-effort provenance stamp।

দুটি inventory টুল (`b2_shim_inventory`, `find_dead_code`) এই helper-এর ওপর নির্ভর
করে, অথচ কোনো টেস্ট ছিল না (test_parity_guard ধরেছিল)। মূল চুক্তি: **কখনোই
caller-কে ক্র্যাশ করাবে না** — git না থাকলে, ডিরেক্টরি না থাকলে, বা git টাইমআউট
হলেও সবসময় একটি dict ফেরত যাবে, আর যেটুকু জানা গেছে সেটুকুই ভরা থাকবে।
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "ci"))

import inventory_provenance as ip  # noqa: E402


def test_returns_all_expected_keys_and_utc_stamp(tmp_path):
    prov = ip.collect_provenance(tmp_path)
    assert set(prov) == {"head_sha", "head_ref", "executed_at_utc", "tree_dirty"}
    # চিহ্ন: ISO-8601, সেকেন্ড-নির্ভুলতা, UTC (Z দিয়ে শেষ)
    assert prov["executed_at_utc"].endswith("Z")
    assert len(prov["executed_at_utc"]) == len("2026-12-13T00:00:00Z")


def test_reads_head_sha_and_ref_from_a_real_repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    (tmp_path / "f.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)

    prov = ip.collect_provenance(tmp_path)
    assert len(prov["head_sha"]) == 40, "git SHA পুরো ৪০ অক্ষরের হওয়া উচিত"
    assert prov["tree_dirty"] is False, "পরিষ্কার গাছে dirty=False"

    (tmp_path / "f.txt").write_text("y", encoding="utf-8")
    assert ip.collect_provenance(tmp_path)["tree_dirty"] is True, "বদলানো ফাইল ধরা পড়বে"


def test_unborn_repo_leaves_sha_and_ref_null(tmp_path):
    # বাংলা: `git init` কিন্তু কোনো commit নেই — rev-parse HEAD ব্যর্থ হয়।
    # Best-effort চুক্তি: ক্র্যাশ নয়, বরং None।
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    prov = ip.collect_provenance(tmp_path)
    assert prov["head_sha"] is None
    assert prov["head_ref"] is None


def test_non_git_directory_never_raises(tmp_path):
    prov = ip.collect_provenance(tmp_path)      # git repo নয়
    assert prov["head_sha"] is None and prov["head_ref"] is None
    assert prov["tree_dirty"] is None


def test_missing_git_binary_is_swallowed(monkeypatch):
    # বাংলা: git ইনস্টল না থাকলে FileNotFoundError (OSError) — চুক্তি অনুযায়ী গিলে ফেলা হয়।
    def boom(*_a, **_k):
        raise FileNotFoundError("git not found")

    monkeypatch.setattr(ip.subprocess, "run", boom)
    prov = ip.collect_provenance(".")
    assert prov["head_sha"] is None
    assert prov["executed_at_utc"].endswith("Z"), "স্ট্যাম্প তবুও থাকবে"


def test_git_timeout_is_swallowed(monkeypatch):
    # বাংলা: ধীর গাছে ১০s টাইমআউট — caller ব্যর্থ হবে না।
    def slow(*_a, **_k):
        raise subprocess.TimeoutExpired(cmd="git", timeout=10)

    monkeypatch.setattr(ip.subprocess, "run", slow)
    prov = ip.collect_provenance(".")
    assert prov["head_sha"] is None and prov["tree_dirty"] is None


def test_accepts_str_root_as_well_as_path(tmp_path):
    # বাংলা: caller দুটোই পাঠায় (`b2_shim_inventory` Path, `find_dead_code` str)।
    assert ip.collect_provenance(str(tmp_path))["executed_at_utc"].endswith("Z")


@pytest.mark.parametrize("bad", ["/nonexistent/path/xyz", ""])
def test_nonexistent_root_is_survivable(bad):
    prov = ip.collect_provenance(bad)
    assert prov["head_sha"] is None
    assert prov["executed_at_utc"].endswith("Z")
