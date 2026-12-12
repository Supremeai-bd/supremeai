"""Wiring batch 4 of the dead-code audit (#892): scheduled-job candidates.

বাংলা: চারটে আগে-অনাথ script-এর caller এখন আছে —
  * ``zero_cost_capacity_probe.py``  → ops-maintenance ``zero-cost-capacity-probe``
  * ``scout/run_scout.py``           → ops-maintenance ``ecosystem-scout``
  * ``eval/cost_per_task.py``,
    ``eval/feedback_to_eval.py``     → run_all_guards ``--self-test`` (PR-time)
এই টেস্টগুলো সেই wiring আর scout-এর নতুন GitHub Search fetch-কে pin করে —
network ছাড়াই (urlopen monkeypatch করা)।
"""

from __future__ import annotations

import io
import json
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ecosystem_scout.sources import github_trending as gt
from nightly_ops_support import nightly_workflow  # noqa: E402 — split nightly workflow loader

WORKFLOW = nightly_workflow()
JOBS = WORKFLOW["jobs"]


def _item(name: str, stars: int = 10, **extra) -> dict:
    return {
        "full_name": name,
        "html_url": f"https://github.com/{name}",
        "description": f"{name} description",
        "stargazers_count": stars,
        "language": "Python",
        "topics": ["ai", "agents"],
        **extra,
    }


# ── GitHub Search fetch (pure parts) ────────────────────────────────────────


def test_build_search_query_windows_and_language():
    now = datetime(2026, 12, 7, 12, tzinfo=UTC)
    assert gt.build_search_query("", "daily", now) == "created:>2026-12-06"
    assert gt.build_search_query("python", "weekly", now) == "created:>2026-11-30 language:python"
    assert gt.build_search_query("", "monthly", now) == "created:>2026-11-07"


def test_build_search_query_rejects_unknown_window():
    with pytest.raises(gt.ScoutFetchError):
        gt.build_search_query("", "hourly")


def test_parse_search_response_maps_fields_and_skips_junk():
    data = {"items": [_item("a/one", 50), {"no_name": True}, "junk", _item("b/two", 5, language=None)]}
    findings = gt.parse_search_response(data, limit=10)
    assert [f.repo_name for f in findings] == ["a/one", "b/two"]
    first = findings[0]
    assert first.repo_url == "https://github.com/a/one"
    assert first.stars == 50
    assert first.language == "python"
    assert first.topics == ["ai", "agents"]
    assert findings[1].language == ""


def test_parse_search_response_respects_limit_and_requires_items():
    assert len(gt.parse_search_response({"items": [_item(f"o/r{i}") for i in range(5)]}, limit=2)) == 2
    for bad in ({}, {"items": None}, [], {"message": "API rate limit exceeded"}):
        with pytest.raises(gt.ScoutFetchError):
            gt.parse_search_response(bad, limit=5)


# ── GitHub Search fetch (network boundary, monkeypatched) ──────────────────


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_real_fetch_calls_official_search_api_with_token(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        seen["auth"] = request.get_header("Authorization")
        seen["timeout"] = timeout
        return _Resp(json.dumps({"items": [_item("x/y", 7)]}).encode())

    monkeypatch.setenv("GITHUB_TOKEN", "tok-123")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    findings = gt.fetch_github_trending(limit=3, since="weekly", use_mock=False)
    assert [f.repo_name for f in findings] == ["x/y"]
    assert seen["url"].startswith("https://api.github.com/search/repositories?")
    assert "sort=stars" in seen["url"] and "per_page=3" in seen["url"]
    assert seen["auth"] == "Bearer tok-123"
    assert seen["timeout"] == 15


def test_real_fetch_failure_is_loud_never_mock(monkeypatch):
    # বাংলা: আগে যেকোনো error-এ চুপচাপ mock ফেরত দিত — এখন তা নিষিদ্ধ।
    def boom(request, timeout):
        raise OSError("network down")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(gt.ScoutFetchError, match="network down"):
        gt.fetch_github_trending(use_mock=False)


def test_mock_mode_is_still_offline(monkeypatch):
    def forbidden(*_a, **_k):
        raise AssertionError("mock mode must not touch the network")

    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    assert gt.fetch_github_trending(limit=2, use_mock=True)


def test_dead_heroku_endpoint_is_gone():
    source = (ROOT / "core/ecosystem_scout/sources/github_trending.py").read_text(encoding="utf-8")
    assert "herokuapp.com/repositories" not in source
    assert "import httpx" not in source


# ── run_scout CLI ──────────────────────────────────────────────────────────


def _load_run_scout():
    import importlib.util

    spec = importlib.util.spec_from_file_location("run_scout_cli", ROOT / "scripts/scout/run_scout.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_run_scout_exit_3_on_fetch_failure(monkeypatch, capsys):
    cli = _load_run_scout()

    def boom(request, timeout):
        raise OSError("offline")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    monkeypatch.setattr(sys, "argv", ["run_scout.py", "--no-mock"])
    assert cli.main() == 3
    assert "scout fetch failed" in capsys.readouterr().err


def test_run_scout_output_payload_in_mock_mode(monkeypatch, tmp_path):
    cli = _load_run_scout()
    out = tmp_path / "scout.json"
    monkeypatch.setattr(sys, "argv", ["run_scout.py", "--limit", "3", "--output", str(out)])
    assert cli.main() == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["source"] == "mock"
    assert payload["fetched"] == 3
    assert {"since", "unique", "recommendations"} <= payload.keys()


# ── ops-maintenance wiring ─────────────────────────────────────────────────


def _runs(job: str) -> str:
    return "\n".join(str(step.get("run", "")) for step in JOBS[job]["steps"])


@pytest.mark.parametrize("job", ["zero-cost-capacity-probe", "ecosystem-scout"])
def test_new_nightly_jobs_are_main_only_read_only_and_bounded(job):
    spec = JOBS[job]
    condition = spec["if"]
    assert "github.ref == 'refs/heads/main'" in condition
    if job == "ecosystem-scout":
        assert "github.event.schedule == '0 21 * * 6'" in condition
    else:
        assert "github.event_name == 'schedule'" in condition
        assert "github.event.schedule == '0 21 * * *'" not in condition
    assert f"',{job},'" in condition
    assert spec["permissions"] == {"contents": "read"}
    assert spec["timeout-minutes"] <= 10
    checkout = spec["steps"][0]
    assert checkout["uses"].startswith("actions/checkout@") and checkout["with"]["persist-credentials"] is False
    for step in spec["steps"]:
        if "uses" in step:
            _assert_sha_pinned(job, step["uses"])


def _assert_sha_pinned(job: str, uses: str) -> None:
    """External actions must be pinned to a 40-char SHA. A repo-local ``./`` composite
    is versioned with this commit, so it is checked by opening it: every external
    action it runs must be SHA-pinned too (and nested local composites recursively)."""
    if uses.startswith("./"):
        action_dir = ROOT / uses
        action_file = next((action_dir / n for n in ("action.yml", "action.yaml") if (action_dir / n).is_file()), None)
        assert action_file is not None, f"{job}: local action has no action.yml: {uses}"
        composite = yaml.safe_load(action_file.read_text(encoding="utf-8"))
        for inner in composite.get("runs", {}).get("steps", []):
            if "uses" in inner:
                _assert_sha_pinned(job, inner["uses"])
        return
    assert "@" in uses, f"{job}: action has no ref: {uses}"
    ref = uses.split("@", 1)[1]
    assert len(ref) == 40, f"{job}: action not SHA-pinned: {uses}"


def test_capacity_probe_is_live_strict_and_spends_no_tokens():
    runs = _runs("zero-cost-capacity-probe")
    assert "zero_cost_capacity_probe.py --self-test" in runs
    assert "zero_cost_capacity_probe.py --live --json --strict" in runs
    assert "infisical_bootstrap.py" in runs
    # বাংলা: probe শুধু models endpoint GET করে — completion URL কখনো নয়।
    probe = (ROOT / "scripts/ops/zero_cost_capacity_probe.py").read_text(encoding="utf-8")
    assert "chat/completions" not in probe and ":generateContent" not in probe


def test_scout_job_is_real_fetch_and_report_only():
    runs = _runs("ecosystem-scout")
    assert "run_scout.py --no-mock" in runs and "--output scout_report.json" in runs
    env = JOBS["ecosystem-scout"]["steps"][2]["env"]
    assert env["GITHUB_TOKEN"] == "${{ github.token }}"
    # Roadmap v2 §4.2: discovery never creates issues.
    assert "gh issue" not in runs and "issues: write" not in json.dumps(JOBS["ecosystem-scout"])


# ── PR-time guard roster ───────────────────────────────────────────────────


def test_eval_transform_self_tests_are_in_guard_roster_and_watched():
    sys.path.insert(0, str(ROOT / "scripts/ci"))
    import run_all_guards
    import run_guards

    roster = [tuple(cmd) for cmd in run_all_guards.GUARDS]
    for script in ("scripts/eval/cost_per_task.py", "scripts/eval/feedback_to_eval.py"):
        assert ("python", script, "--self-test") in roster
        assert run_all_guards.is_fast(["python", script, "--self-test"])
        assert run_guards.WATCH_PATHS[Path(script).name] == (script,)
