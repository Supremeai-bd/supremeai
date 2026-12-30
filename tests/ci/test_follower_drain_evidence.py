"""#2094 F: follower auto-drain merges only when the green evidence is still valid on current main.

বাংলা: branch protection strict নয় — CLEAN মানে up-to-date নয়। follower সরাসরি merge হওয়ার আগে তার সবুজ
`PR Verification` যে base-এ চলেছিল তার পর থেকে main-এর পরিবর্তন (Δmain) PR-এর সাথে মিথস্ক্রিয়া করে কিনা —
base_refresh_reuse-এর একই `classify()` নিয়মে। অপ্রমাণিত = drain নয় (fail-closed)।
"""

from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from ops.ci import base_refresh_reuse as brr

REPO = "Supremeai-bd/supremeai"
HEAD, TESTED, MAIN = "h" * 40, "t" * 40, "m" * 40
ROOT = Path(__file__).resolve().parents[2]


def _b64(text):
    return {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}


def _api(*, main_files=(), pr_files=("apps/core/a.py",), base=TESTED, verify="success", contents=None, prs=None):
    contents = {"apps/core/a.py": "x = 1\n", "docs/b.md": "notes\n", **(contents or {})}

    def api(endpoint):
        if "/runs?head_sha=" in endpoint:
            pulls = [{"number": 5, "base": {"sha": base}}] if prs is None else prs
            return {"workflow_runs": [{"id": 9, "event": "pull_request", "head_sha": HEAD, "pull_requests": pulls}]}
        if endpoint.endswith("/runs/9/jobs?per_page=100"):
            return {"jobs": [{"name": "PR Verification", "conclusion": verify}]}
        if f"/compare/{MAIN}...{HEAD}" in endpoint:
            return {"files": [{"filename": f, "status": "modified"} for f in pr_files]}
        if f"/compare/{TESTED}...{MAIN}" in endpoint:
            return {"files": [{"filename": f, "status": "modified"} for f in main_files]}
        if "/contents/" in endpoint:
            path = endpoint.split("/contents/", 1)[1].split("?", 1)[0]
            return _b64(contents[path])
        raise AssertionError(endpoint)

    return api


def test_green_on_the_current_main_is_current_without_any_diff_reads():
    assert brr.evidence_current(REPO, 5, HEAD, MAIN, api=_api(base=MAIN)) == {
        "current": True, "reason": "tested_on_current_main"}


def test_disjoint_main_move_keeps_the_evidence():
    out = brr.evidence_current(REPO, 5, HEAD, MAIN, api=_api(main_files=["docs/b.md"]))
    assert out["current"] is True and out["reason"] == "disjoint" and out["tested_base"] == TESTED


@pytest.mark.parametrize("main_files,contents,reason", [
    (["apps/core/a.py"], None, "overlap:apps/core/a.py"),
    (["requirements.txt"], {"requirements.txt": "x\n"}, "shared:requirements.txt"),
    (["apps/core/dep.py"], {"apps/core/a.py": "import dep\n", "apps/core/dep.py": "y = 2\n"}, "import:pr:apps/core/a.py"),
])
def test_interacting_main_move_blocks_the_drain(main_files, contents, reason):
    out = brr.evidence_current(REPO, 5, HEAD, MAIN, api=_api(main_files=main_files, contents=contents))
    assert out["current"] is False and out["reason"].startswith(reason)


@pytest.mark.parametrize("kwargs,reason", [
    ({"verify": "failure"}, "unproven:no_verified_run_for_head"),
    ({"prs": []}, "unproven:tested_base_unknown"),
    ({"prs": [{"number": 6, "base": {"sha": TESTED}}]}, "unproven:tested_base_unknown"),
])
def test_unknown_tested_base_is_never_a_guess(kwargs, reason):
    assert brr.evidence_current(REPO, 5, HEAD, MAIN, api=_api(**kwargs)) == {"current": False, "reason": reason}


def test_api_failure_is_not_current():
    def boom(endpoint):
        raise RuntimeError("503")

    assert brr.evidence_current(REPO, 5, HEAD, MAIN, api=boom)["reason"] == "evidence_unavailable:RuntimeError"


def _sync_module():
    spec = importlib.util.spec_from_file_location("sync_drain_f", ROOT / "ops/ci/sync_pr_queue_labels.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_drain_skips_a_clean_green_follower_whose_evidence_is_stale(monkeypatch, capsys):
    m = _sync_module()
    entries = [{"repo": "supremeai", "pr": 1, "status": "open"}, {"repo": "supremeai", "pr": 7, "status": "open"}]
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: ({f"core/f{pr}.py"}, "MERGEABLE", False))
    view = {"headRefOid": "sha7", "isDraft": False, "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN",
            "files": [{"path": "core/f7.py"}],
            "statusCheckRollup": [{"name": "PR Verification", "status": "COMPLETED", "conclusion": "SUCCESS"}]}
    monkeypatch.setattr(subprocess, "check_output", lambda cmd, **kw: json.dumps(view))
    monkeypatch.setattr(subprocess, "call", lambda *a, **k: pytest.fail("stale evidence must never be merged"))
    seen = []
    monkeypatch.setattr(m, "_follower_evidence_current",
                        lambda repo, pr, sha: seen.append((repo, pr, sha)) or (False, "overlap:core/f7.py"))
    assert m.drain_follower_prs(entries, "supremeai", pr_labels={}, dry=False) == {"merged": [], "updated": []}
    assert seen == [("supremeai", 7, "sha7")] and "overlap:core/f7.py" in capsys.readouterr().out


def test_drain_evidence_wrapper_reads_main_and_fails_closed(monkeypatch):
    m = _sync_module()
    calls = []

    def fake_gh(args, attempts=2):
        calls.append(args[1])
        if args[1].endswith("/git/ref/heads/main"):
            return json.dumps({"object": {"sha": MAIN}})
        raise RuntimeError("unreachable")

    monkeypatch.setattr(m, "_gh", fake_gh)
    seen = {}
    monkeypatch.setattr(brr, "evidence_current", lambda repo, n, sha, main, api: seen.update(
        repo=repo, n=n, sha=sha, main=main) or {"current": True, "reason": "disjoint"})
    monkeypatch.setitem(sys.modules, "base_refresh_reuse", brr)
    assert m._follower_evidence_current("supremeai", 7, HEAD) == (True, "disjoint")
    assert seen == {"repo": REPO, "n": 7, "sha": HEAD, "main": MAIN}
    monkeypatch.setattr(m, "_gh", lambda args, attempts=2: (_ for _ in ()).throw(RuntimeError("x")))
    assert m._follower_evidence_current("supremeai", 7, HEAD) == (False, "main_unknown:RuntimeError")
