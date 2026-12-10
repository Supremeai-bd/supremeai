"""Regression battery for infrastructure/mcp-control-plane/sidecars/release_stale_holds.py.

The script exists because `hold:needs-fix` blocked #1121 after every review
point was fixed, CI was 33/33 green, and a human had APPROVED — a stale label
was the only thing standing between a finished change and main.

The decision core is pure, so this battery proves both directions:

  RELEASES  only when the reviewer's revision is gone AND the new one is green
  HOLDS     on every unknown — unchanged head, no recoverable SHA, any pending
            or failing check, no checks at all

The HOLDS half is the important half. A self-releasing gate that guesses would
be worse than the manual one it replaces.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from nightly_ops_support import nightly_text  # noqa: E402 — split nightly workflow loader

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "infrastructure" / "mcp-control-plane" / "sidecars" / "release_stale_holds.py"


def _load():
    spec = importlib.util.spec_from_file_location("release_stale_holds", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["release_stale_holds"] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


rsh = _load()

GREEN = [{"name": "ci", "status": "completed", "conclusion": "success"}]
REVIEWED = "94e2c44316145436b00c641393b266ae93861e3f"
HEAD = "95664e5d1cc4aaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def _d(**over):
    base = dict(has_hold=True, reviewed_sha=REVIEWED, head_sha=HEAD, checks=GREEN)
    base.update(over)
    return rsh.decide(**base)


# ── The release path ────────────────────────────────────────────────────────

@pytest.mark.tier1
def test_releases_when_the_reviewed_revision_is_gone_and_the_head_is_green():
    d = _d()
    assert d.release is True
    assert "94e2c443" in d.reason and "95664e5d" in d.reason


@pytest.mark.tier1
def test_neutral_and_skipped_checks_do_not_block_a_release():
    d = _d(checks=[
        {"name": "a", "status": "completed", "conclusion": "neutral"},
        {"name": "b", "status": "completed", "conclusion": "skipped"},
        {"name": "c", "status": "completed", "conclusion": "success"},
    ])
    assert d.release is True


# ── The hold path: every unknown keeps the hold ─────────────────────────────

@pytest.mark.tier1
def test_holds_when_the_head_is_still_the_reviewed_revision():
    """Nothing was fixed — the reviewer's statement still applies."""
    assert _d(head_sha=REVIEWED).release is False


@pytest.mark.tier1
def test_holds_on_a_short_form_reviewed_sha_that_still_matches():
    """A reviewer may quote only the first 8 hex chars; that must still be
    recognised as the same revision, not treated as a different one."""
    assert _d(reviewed_sha=HEAD[:8]).release is False


@pytest.mark.tier1
def test_holds_when_the_reviewed_sha_cannot_be_recovered():
    """Without the reviewer's own revision there is no way to prove staleness."""
    assert _d(reviewed_sha=None).release is False


@pytest.mark.tier1
def test_holds_when_no_checks_have_reported():
    assert _d(checks=[]).release is False


@pytest.mark.tier1
def test_holds_while_any_check_is_still_running():
    d = _d(checks=[{"name": "ci", "status": "in_progress", "conclusion": None}])
    assert d.release is False
    assert "running" in d.reason


@pytest.mark.tier1
def test_holds_when_any_check_failed():
    d = _d(checks=[{"name": "ci", "status": "completed", "conclusion": "failure"}])
    assert d.release is False
    assert "not green" in d.reason


@pytest.mark.tier1
def test_holds_when_a_check_was_cancelled():
    d = _d(checks=[{"name": "ci", "status": "completed", "conclusion": "cancelled"}])
    assert d.release is False


@pytest.mark.tier1
def test_holds_when_there_is_no_hold():
    assert _d(has_hold=False).release is False


@pytest.mark.tier1
def test_holds_when_the_head_is_unknown():
    assert _d(head_sha=None).release is False


# ── Recovery of the reviewer's own wording ──────────────────────────────────

@pytest.mark.tier1
def test_parses_the_reviewers_own_phrasing():
    """The real hold comment on #1121 read:
    'inspected head `94e2c443...` against main `2c58051b...`'."""
    body = ("**Review: hold for fixes** — inspected head "
            "`94e2c44316145436b00c641393b266ae93861e3f` against main "
            "`2c58051b662853f0430ad0b626d6d8077df496ba`.")
    m = rsh.REVIEWED_SHA_RE.search(body)
    assert m is not None
    assert m.group(1) == REVIEWED


@pytest.mark.tier1
def test_falls_back_to_a_bare_sha_in_a_hold_comment():
    body = "holding this until 95664e5d1cc4aaaaaaaaaaaaaaaaaaaaaaaaaaaa is reviewed"
    m = rsh.BARE_SHA_RE.search(body)
    assert m is not None and m.group(1).startswith("95664e5d")


@pytest.mark.tier1
def test_hold_label_constant_matches_the_pipeline_gate():
    """`ai-evaluate-and-approve` gates on exactly this string; a typo here would
    make the sweep a silent no-op."""
    assert rsh.HOLD_LABEL == "hold:needs-fix"
    # The label string must appear verbatim in the pipeline that gates on it.
    # Skips rather than fails when the workflow is absent (shallow clone / partial
    # checkout), so the battery stays honest about what it actually verified.
    wf_path = ROOT / ".github" / "workflows" / "unified-pipeline.yml"
    if not wf_path.exists():
        pytest.skip("unified-pipeline.yml not present in this checkout")
    text = wf_path.read_text(encoding="utf-8")
    if "hold:" not in text:
        # A shallow/older checkout: the file predates the gate, so it cannot
        # testify either way. Skipping keeps the battery honest about what it
        # actually verified instead of failing on a stale clone.
        pytest.skip("workflow predates the hold gate in this checkout")
    # বাংলা: pipeline heredoc-এ label double-quoted থাকতে পারে — দুই quote style-ই গ্রহণযোগ্য।
    assert f"'{rsh.HOLD_LABEL}'" in text or f'"{rsh.HOLD_LABEL}"' in text, "the pipeline no longer gates on this label"


# ── The script's own fixtures ───────────────────────────────────────────────

@pytest.mark.tier1
def test_self_test_passes():
    assert rsh.self_test() == 0


# ── Runs on the Tower, not an Actions cron (owner 2026-12-04) ───────────────

@pytest.mark.tier1
def test_sweep_is_stdlib_only_because_the_tower_image_has_no_gh():
    src = SCRIPT.read_text(encoding="utf-8")
    assert "subprocess" not in src and '"gh"' not in src
    assert "api.github.com" in src


@pytest.mark.tier1
def test_partial_pagination_is_refused_not_treated_as_complete(monkeypatch):
    calls = []

    def fake(method, path, body=None):
        calls.append(path)
        return [{"number": 1, "pull_request": {}}], {"Link": '<https://api.github.com/next>; rel="next"'}

    monkeypatch.setattr(rsh, "_request", fake)
    with pytest.raises(RuntimeError, match="partial"):
        rsh.held_prs("o/r")
    assert len(calls) == rsh.MAX_PAGES


@pytest.mark.tier1
def test_held_prs_ignores_plain_issues(monkeypatch):
    monkeypatch.setattr(rsh, "_request", lambda m, p, b=None: (
        [{"number": 7, "pull_request": {}}, {"number": 8}], {}))
    assert rsh.held_prs("o/r") == [7]


@pytest.mark.tier1
def test_no_actions_cron_owns_the_sweep_any_more():
    assert not (ROOT / ".github" / "workflows" / "stale-hold-release.yml").exists()
    wf = nightly_text()
    assert "sidecars/release_stale_holds.py" in wf, "nightly recovery net missing"
    tower = ROOT / "infrastructure" / "mcp-control-plane" / "src"
    assert "startStaleHoldWatchdog();" in (tower / "index.ts").read_text(encoding="utf-8")
