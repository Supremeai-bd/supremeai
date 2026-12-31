"""Hermetic contracts for the warning-only pre-push freshness advisory."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ops.ci import pr_branch_freshness as freshness  # noqa: E402


BASE_ROWS = (
    "refs/heads/topic deadbeef refs/heads/topic 0000000000000000000000000000000000000000\n"
)


def _git_map(monkeypatch, responses):
    calls = []

    def fake_git(args, *, timeout=freshness.FETCH_TIMEOUT_SECONDS):
        calls.append((list(args), timeout))
        for prefix, response in responses:
            if args[: len(prefix)] == list(prefix):
                return response
        return 0, ""

    monkeypatch.setattr(freshness, "_git", fake_git)
    return calls


def test_parse_and_filter_refs_handles_tags_deletions_main_and_multiple_refs() -> None:
    refs = "\n".join(
        [
            "",  # ignored malformed line
            "refs/heads/topic aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa refs/heads/topic "
            "0000000000000000000000000000000000000000",
            "refs/heads/old 0000000000000000000000000000000000000000 refs/heads/old "
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "refs/tags/v1 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa refs/tags/v1 "
            "0000000000000000000000000000000000000000",
            "refs/heads/main aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa refs/heads/main "
            "0000000000000000000000000000000000000000",
            "refs/heads/topic2 cccccccccccccccccccccccccccccccccccccccc refs/heads/topic2 "
            "0000000000000000000000000000000000000000",
        ]
    )
    parsed = freshness.parse_push_refs(refs)
    eligible = freshness._eligible_refs(parsed, "main")
    assert [branch for branch, _sha in eligible] == ["topic", "topic2"]
    assert eligible[0][1] == "a" * 40


def test_fresh_uses_exact_pushed_sha_and_fetches_configured_remote(monkeypatch, capsys) -> None:
    calls = _git_map(
        monkeypatch,
        [
            (("remote", "get-url", "--push", "fork"), (0, "https://example.invalid/fork.git")),
            (("rev-parse", "--is-shallow-repository"), (0, "false")),
            (("fetch",), (0, "")),
            (("merge-base", "--is-ancestor", "refs/remotes/upstream/main", "deadbeef"), (0, "")),
        ],
    )
    assert freshness.check_push(
        BASE_ROWS,
        push_remote="fork",
        push_url="https://example.invalid/fork.git",
        base_remote="upstream",
    ) == 0
    output = capsys.readouterr().out
    assert "status=fresh" in output
    assert "deadbeef" in output
    assert "https://" not in output
    assert any("refs/heads/main:refs/remotes/upstream/main" in " ".join(args) for args, _ in calls)
    assert all(timeout <= freshness.FETCH_TIMEOUT_SECONDS for _args, timeout in calls)


def test_behind_or_diverged_is_warning_not_block(monkeypatch, capsys) -> None:
    _git_map(
        monkeypatch,
        [
            (("rev-parse", "--is-shallow-repository"), (0, "false")),
            (("fetch",), (0, "")),
            (("merge-base", "--is-ancestor", "refs/remotes/origin/main", "deadbeef"), (1, "")),
            (("merge-base", "--is-ancestor", "deadbeef", "refs/remotes/origin/main"), (0, "")),
        ],
    )
    assert freshness.check_push(
        BASE_ROWS, push_remote="origin", base_remote="origin"
    ) == 0
    assert "status=behind" in capsys.readouterr().out


def test_diverged_ref_is_reported_separately(monkeypatch, capsys) -> None:
    _git_map(
        monkeypatch,
        [
            (("rev-parse", "--is-shallow-repository"), (0, "false")),
            (("fetch",), (0, "")),
            (("merge-base", "--is-ancestor", "refs/remotes/origin/main", "deadbeef"), (1, "")),
            (("merge-base", "--is-ancestor", "deadbeef", "refs/remotes/origin/main"), (1, "")),
        ],
    )
    assert freshness.check_push(BASE_ROWS, push_remote="origin", base_remote="origin") == 0
    assert "status=diverged" in capsys.readouterr().out


def test_multiple_branch_pushes_are_unknown_without_fetch(monkeypatch, capsys) -> None:
    calls = _git_map(monkeypatch, [])
    two_refs = BASE_ROWS + (
        "refs/heads/other cafebabe refs/heads/other 0000000000000000000000000000000000000000\n"
    )
    assert freshness.check_push(two_refs, push_remote="origin", base_remote="origin") == 0
    assert "multiple_ref_base_policy_not_proven" in capsys.readouterr().out
    assert calls == []


def test_unknown_when_base_remote_is_not_configured_without_network(monkeypatch, capsys) -> None:
    calls = _git_map(monkeypatch, [])
    assert freshness.check_push(BASE_ROWS, push_remote="fork", base_remote=None) == 0
    assert "status=unknown" in capsys.readouterr().out
    assert calls == []


def test_fetch_failure_and_timeout_are_unknown_and_nonblocking(monkeypatch, capsys) -> None:
    _git_map(
        monkeypatch,
        [
            (("rev-parse", "--is-shallow-repository"), (0, "false")),
            (("fetch",), (124, "")),
        ],
    )
    assert freshness.check_push(BASE_ROWS, push_remote="origin", base_remote="upstream") == 0
    assert "reason=base_fetch_failed_or_timed_out" in capsys.readouterr().out


def test_shallow_or_missing_history_is_unknown(monkeypatch, capsys) -> None:
    _git_map(monkeypatch, [(("rev-parse", "--is-shallow-repository"), (0, "true"))])
    assert freshness.check_push(BASE_ROWS, push_remote="origin", base_remote="origin") == 0
    assert "reason=shallow_or_unavailable_history" in capsys.readouterr().out


def test_missing_pushed_commit_object_is_unknown(monkeypatch, capsys) -> None:
    _git_map(
        monkeypatch,
        [
            (("rev-parse", "--is-shallow-repository"), (0, "false")),
            (("fetch",), (0, "")),
            (("cat-file", "-e", "deadbeef^{commit}"), (1, "")),
        ],
    )
    assert freshness.check_push(BASE_ROWS, push_remote="origin", base_remote="origin") == 0
    assert "reason=commit_object_missing" in capsys.readouterr().out


def test_unverified_push_remote_mapping_is_unknown_and_never_logs_url(monkeypatch, capsys) -> None:
    _git_map(monkeypatch, [(("remote", "get-url", "--push", "origin"), (0, "different-secret-url"))])
    assert freshness.check_push(
        BASE_ROWS,
        push_remote="origin",
        push_url="credential-bearing-private-url",
        base_remote="upstream",
    ) == 0
    out = capsys.readouterr().out
    assert "push_remote_mapping_unverified" in out
    assert "credential-bearing" not in out


def test_checker_failures_and_ambiguous_config_never_block(monkeypatch, capsys) -> None:
    assert freshness.check_push(BASE_ROWS, push_remote="bad name", base_remote="upstream") == 0
    assert "status=unknown" in capsys.readouterr().out
    assert freshness.check_push(BASE_ROWS, push_remote="origin", base_remote="upstream", base_branch="../x") == 0
    assert "status=unknown" in capsys.readouterr().out


def test_main_lane_never_cancels_and_pr_lane_cancels_only_same_pr() -> None:
    unified = (ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8")
    pr_lane = (ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8")
    # Main lane: never cancel (deploy safety). PR lane (P1, 2026-12-27): per-PR
    # group — a new push cancels only the same PR's stale run, never others'.
    assert "cancel-in-progress: false" in unified
    assert "group: ci-pr-${{ github.event.pull_request.number || github.run_id }}" in pr_lane
    assert "cancel-in-progress: true" in pr_lane or "vars.CORE_CI_AUTOFIX_CONTINUE" in pr_lane  # বাংলা (Phase 0.5): vars-gated default-true
