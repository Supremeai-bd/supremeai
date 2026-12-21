"""`_changed_files` boundary (#2637): a 0-file PR is complete-empty, not incomplete.

The owner precheck fails closed on `BlockLanding` (rank gate red) for any PR whose
`changed_files` is 0 — e.g. an empty-commit sync PR — even though `admin_reasons`
explicitly documents an empty file list as routine. Non-int / negative / over-cap
counts and page-length mismatches must keep failing closed.
"""

from __future__ import annotations

import pytest

from ops.ci import tiny_brain_pr_guard as guard


def test_zero_file_pr_returns_empty_list_without_api_calls():
    def _boom(url: str):  # pragma: no cover - must never be hit
        raise AssertionError(f"unexpected API call for 0-file diff: {url}")

    assert guard._changed_files("repos/r/pulls/1", 0, _boom) == []


def test_invalid_counts_still_fail_closed():
    for bad in (-1, 3001, None, "0", 3.0):
        try:
            guard._changed_files("repos/r/pulls/1", bad, lambda url: [])
        except guard.BlockLanding as exc:
            assert "changed_paths_incomplete" in str(exc)
        else:  # pragma: no cover
            raise AssertionError(f"count={bad!r} should fail closed")


def test_page_length_mismatch_still_fails_closed():
    # count=1 but the files endpoint returns nothing → partial/tampered evidence.
    try:
        guard._changed_files("repos/r/pulls/1", 1, lambda url: [])
    except guard.BlockLanding as exc:
        assert "changed_paths_incomplete" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("short page should fail closed")
