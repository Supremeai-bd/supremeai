"""tests/ci/test_pr_battery_split.py — PR battery shard split কোনো টেস্ট হারায় না বা দ্বিগুণ করে না।"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops" / "ci"))

import split_battery_args as sba  # noqa: E402


def test_real_battery_list_is_partitioned_exactly_once_into_three_shards():
    flags, tests = sba.load_entries(ROOT / "config/ci/pr-battery.args")
    buckets = sba.partition(tests, 3, ROOT)
    flat = [t for b in buckets for t in b]
    assert sorted(flat) == sorted(tests)
    assert len(flat) == len(set(flat)) == len(tests)
    assert flags, "pytest flags must exist in the battery list"


def test_partition_is_deterministic_and_balanced_by_size(tmp_path: Path):
    sizes = {"a.py": 900, "b.py": 800, "c.py": 300, "d.py": 200, "e.py": 100}
    for name, size in sizes.items():
        (tmp_path / name).write_text("x" * size, encoding="utf-8")
    first = sba.partition(list(sizes), 2, tmp_path)
    second = sba.partition(list(sizes), 2, tmp_path)
    assert first == second
    loads = [sum(sizes[t] for t in b) for b in first]
    assert max(loads) - min(loads) <= 900  # LPT: স্থূল সমতা


def test_flags_are_kept_in_every_shard_and_out_file_written(tmp_path: Path):
    config = tmp_path / "pr.args"
    config.write_text("-q\n--timeout=90\nx/test_one.py\n# comment\nx/test_two.py\n", encoding="utf-8")
    out = tmp_path / "shard.args"
    assert sba.main(["--config", str(config), "--root", str(tmp_path), "--shards", "2", "--index", "2", "--out", str(out)]) == 0
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines[:2] == ["-q", "--timeout=90"]
    assert len(lines) == 3  # flags + একটি test path


def test_invalid_index_is_rejected(tmp_path: Path):
    config = tmp_path / "pr.args"
    config.write_text("-q\nx.py\n", encoding="utf-8")
    try:
        sba.main(["--config", str(config), "--shards", "2", "--index", "3", "--out", str(tmp_path / "o")])
    except SystemExit as exc:
        assert exc.code != 0
    else:
        raise AssertionError("index out of range must fail")
