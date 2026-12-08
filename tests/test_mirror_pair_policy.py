"""mirror_pair_policy — baseline duplicate pairs must justify themselves.

বাংলা: মূল লজিক আগে `detect_new_duplicates.py`-এ ছিল, কিন্তু সেটা ইতিমধ্যেই
১,৪৭০ লাইনের monolith, তাই policy আলাদা করা হলো। এখানকার মূল নীতিটা হলো:
baseline-এ থাকা = পুরনো, ন্যায্য নয়।
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ci"))

import mirror_pair_policy as policy  # noqa: E402

TODAY = "2026-12-07"


def _pair(**kw):
    base = {
        "repo_a": "supremeai",
        "path_a": "a.ts",
        "repo_b": "supremeai-public",
        "path_b": "b.ts",
        "kind": "exact",
        "lines": 10,
    }
    base.update(kw)
    return base


def test_no_allowlist_means_unexplained() -> None:
    got = policy.classify_baseline({"pairs": [_pair()]}, [], TODAY)
    assert got[0]["classification"] == "unexplained"


def test_allowlist_makes_it_intentional() -> None:
    entries = [{"glob": "supremeai-public:b.ts", "expiry": "2099-01-01", "reason": "shared"}]
    got = policy.classify_baseline({"pairs": [_pair()]}, entries, TODAY)
    assert got[0]["classification"] == "intentional"


def test_debt_stays_debt() -> None:
    """Flattening debt into intentional would hide real duplication work."""
    entries = [{
        "glob": "supremeai-public:b.ts", "expiry": "2099-01-01",
        "classification": "debt", "reason": "two implementations",
    }]
    got = policy.classify_baseline({"pairs": [_pair()]}, entries, TODAY)
    assert got[0]["classification"] == "debt"


def test_expired_entry_becomes_unexplained() -> None:
    entries = [{"glob": "supremeai-public:b.ts", "expiry": "2020-01-01", "reason": "old"}]
    got = policy.classify_baseline({"pairs": [_pair()]}, entries, TODAY)
    assert got[0]["classification"] == "unexplained"
    assert "EXPIRED" in got[0]["reason"]


def test_unknown_classification_is_not_trusted() -> None:
    """A typo in a classification must fail closed, not silently pass."""
    entries = [{
        "glob": "supremeai-public:b.ts", "expiry": "2099-01-01",
        "classification": "probabaly-fine", "reason": "?",
    }]
    got = policy.classify_baseline({"pairs": [_pair()]}, entries, TODAY)
    assert got[0]["classification"] == "unexplained"


def test_either_side_can_satisfy_the_glob() -> None:
    """The glob matches 'repo:path' on either side of the pair."""
    entries = [{"glob": "supremeai:a.ts", "expiry": "2099-01-01", "reason": "r"}]
    got = policy.classify_baseline({"pairs": [_pair()]}, entries, TODAY)
    assert got[0]["classification"] == "intentional"


def test_unexplained_pairs_filters_correctly() -> None:
    baseline = {"pairs": [_pair(), _pair(path_b="c.ts")]}
    entries = [{"glob": "supremeai-public:c.ts", "expiry": "2099-01-01", "reason": "r"}]
    bad = policy.unexplained_pairs(baseline, entries, TODAY)
    assert len(bad) == 1 and bad[0]["path_b"] == "b.ts"


def test_empty_baseline_is_not_an_error() -> None:
    assert policy.classify_baseline({}, [], TODAY) == []
    assert policy.unexplained_pairs({"pairs": []}, [], TODAY) == []
