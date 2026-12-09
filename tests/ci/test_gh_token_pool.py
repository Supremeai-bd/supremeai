"""Unit tests for scripts/ci/gh_token_pool.py (95% rotation & fallback)."""
from __future__ import annotations

import pytest

from scripts.ci import gh_token_pool


def test_rotates_away_at_95_percent_usage():
    # Token A is at 96% used (200/5000 remaining) -> must rotate to Token B (4500/5000)
    candidates = [("app-1", "tok-a"), ("app-2", "tok-b"), ("pat:self_heal_pat", "tok-c")]
    quotas = {
        "tok-a": (200, 5000),
        "tok-b": (4500, 5000),
        "tok-c": (3000, 5000),
    }
    best = gh_token_pool.select_best_token(candidates, probe_fn=lambda t: quotas.get(t))
    assert best is not None
    assert best.source == "app-2"
    assert best.token == "tok-b"


def test_skips_failing_or_rate_limited_tokens():
    # Token A returns None (401/403), Token B is at 98% used, Token C is healthy
    candidates = [("app-1", "tok-a"), ("app-2", "tok-b"), ("github-token", "tok-c")]
    quotas = {
        "tok-a": None,
        "tok-b": (50, 5000),
        "tok-c": (900, 1000),
    }
    best = gh_token_pool.select_best_token(candidates, probe_fn=lambda t: quotas.get(t))
    assert best is not None
    assert best.source == "github-token"
    assert best.token == "tok-c"


def test_picks_highest_remaining_if_all_above_95_percent():
    candidates = [("app-1", "tok-a"), ("app-2", "tok-b")]
    quotas = {
        "tok-a": (10, 5000),
        "tok-b": (120, 5000),
    }
    best = gh_token_pool.select_best_token(candidates, probe_fn=lambda t: quotas.get(t))
    assert best is not None
    assert best.source == "app-2"


def test_failed_app_mint_logs_no_secrets_and_tries_fallback(monkeypatch, capsys):
    def fail(*args):
        raise RuntimeError("private-secret")

    monkeypatch.setattr(gh_token_pool, "_mint_installation_token", fail)
    candidates = gh_token_pool.collect_candidates({
        "GITHUB_APP_ID": "123", "GITHUB_APP_INSTALLATION_ID": "456",
        "GITHUB_APP_PRIVATE_KEY": "private-secret", "GITHUB_TOKEN": "fallback-token",
    })
    assert candidates == [("github-token", "fallback-token")]
    error = capsys.readouterr().err
    assert "app-1 token unavailable" in error
    assert "private-secret" not in error
    assert "fallback-token" not in error


def test_main_github_env_masks_and_writes(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / "github_env.txt"
    monkeypatch.setenv("GITHUB_ENV", str(env_file))
    monkeypatch.setattr(gh_token_pool, "collect_candidates", lambda: [("app-2", "secret-tok-123")])
    monkeypatch.setattr(gh_token_pool, "_probe_rate_limit", lambda _t: (4900, 5000))

    rc = gh_token_pool.main(["--github-env"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "::add-mask::secret-tok-123" in out
    assert "selected=app-2 remaining=4900/5000 used=2.0%" in out
    assert env_file.read_text(encoding="utf-8") == "GH_TOKEN=secret-tok-123\n"


def test_app_mint_failure_is_skipped_visibly_without_leaking(monkeypatch, capsys):
    import urllib.error

    def _boom(*_a, **_k):
        raise urllib.error.URLError("network down")

    monkeypatch.setattr(gh_token_pool, "_mint_installation_token", _boom)
    env = {"GITHUB_APP_ID": "1", "GITHUB_APP_INSTALLATION_ID": "2", "GITHUB_APP_PRIVATE_KEY": "pem-secret", "SYNC_PAT": "pat-x"}
    assert [src for src, _ in gh_token_pool.collect_candidates(env)] == ["pat:sync_pat"]
    out = capsys.readouterr().out
    assert "app-1 token mint failed (URLError)" in out and "pem-secret" not in out
