"""Clone-report parsing for the duplicate regression gate.

The gate fails a PR when it adds genuinely NEW clones, so the parser is the
load-bearing part: a path that is not normalised to repo-relative form, or a
change that only touches already-known clones, must not be reported as new.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))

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
    for mirror in ("browser/url_policy.py", "studio/**", "core/github/**", "scripts/ops/**"):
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
