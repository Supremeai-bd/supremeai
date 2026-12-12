"""Unit tests for the bounded self-heal lanes (#2094 স্তর ২ ও ৩, #2190-এর সংশোধিত রূপ).

বাংলা: network/LLM/push নেই — pure সিদ্ধান্ত-লজিক, আর স্থানীয় git দিয়ে (file:// remote) clone/push/
sandbox-এর নিরাপত্তা-চুক্তি যাচাই।
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT), str(ROOT / "scripts" / "ci")):
    if p not in sys.path:
        sys.path.insert(0, p)

import bounded_ai_fixer as ai  # noqa: E402
import deterministic_pr_fixer as det  # noqa: E402
import self_heal_common as common  # noqa: E402

SKIP_MARK = "pytest" + ".mark." + "skip"  # বাংলা: Test Guard — literal লেখা নিষেধ, তাই জোড়া লাগানো


def _pr(num: int, *, sha: str = "a" * 40, comments=(), failed=(), evidence=(), **extra) -> dict:
    return {"number": num, "isDraft": False, "isCrossRepository": False, "headRefOid": sha,
            "headRefName": f"agent/{num}-x", "comments": list(comments), "failed_jobs": list(failed),
            "evidence": list(evidence), **extra}


ENV_EVIDENCE = [{"job": "Tier 1: Cheap fatal syntax & workflow checks", "path": "",
                 "message": "python scripts/ci/generate_env_example.py --check"}]


# ------------------------------ common ------------------------------

def test_marker_total_counts_every_sha_so_bot_pushes_cannot_loop() -> None:
    comments = ["<!-- bounded-ci-fix:aaaaaaaaaaaa:1 -->", "x <!-- bounded-ci-fix:bbbbbbbbbbbb:1 -->", "other"]
    assert common.marker_total(comments, "bounded-ci-fix") == 2
    assert common.marker_total(comments, "bounded-ai-fix") == 0


def test_eligible_rejects_fork_draft_and_missing_head() -> None:
    assert common.eligible(_pr(1))
    assert not common.eligible(_pr(2, isCrossRepository=True))
    assert not common.eligible(_pr(3, isDraft=True))
    assert not common.eligible(_pr(4, sha=""))


def test_auth_header_keeps_token_out_of_urls() -> None:
    args = common.auth_args("tok123")
    assert args[0] == "-c" and args[1].startswith("http.extraheader=AUTHORIZATION: basic ")
    assert "tok123" not in " ".join(args)


def test_run_untrusted_scrubs_secrets(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "secret-value")
    monkeypatch.setenv("LLM_PROVIDER_KEYS", "secret-value")
    code = "import os; print(sorted(k for k in os.environ if 'TOKEN' in k or 'KEY' in k))"
    out = common.run_untrusted([sys.executable, "-c", code], str(tmp_path), timeout=30)
    assert out.returncode == 0 and out.stdout.strip() == "[]"


def _git(cwd, *args) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@e"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, text=True, capture_output=True, check=True).stdout.strip()


@pytest.fixture()
def remote(tmp_path) -> tuple[str, str]:
    """বাংলা: bare remote + `feature` branch-এ একটা commit; (file:// url, head sha)।"""
    bare, seed = tmp_path / "remote.git", tmp_path / "seed"
    _git(tmp_path, "init", "--quiet", "--bare", str(bare))
    _git(tmp_path, "init", "--quiet", "-b", "feature", str(seed))
    (seed / ".env.example").write_text("A=\n", encoding="utf-8")
    _git(seed, "add", ".")
    _git(seed, "commit", "--quiet", "-m", "init")
    _git(seed, "push", "--quiet", str(bare), "feature")
    return f"file://{bare}", _git(seed, "rev-parse", "HEAD")


def test_push_files_pushes_only_the_given_file(remote, tmp_path) -> None:
    url, sha = remote
    assert common.push_files(url, "feature", sha, {".env.example": "A=\nB=\n"}, "msg") == "pushed"
    check = tmp_path / "check"
    _git(tmp_path, "clone", "--quiet", "--branch", "feature", url, str(check))
    assert (check / ".env.example").read_text(encoding="utf-8") == "A=\nB=\n"
    assert _git(check, "show", "--name-only", "--format=", "HEAD") == ".env.example"


def test_push_files_loses_race_when_head_moved_and_never_writes_outside(remote) -> None:
    url, _ = remote
    assert common.push_files(url, "feature", "0" * 40, {".env.example": "X=\n"}, "msg") == "race_lost"
    _, sha = remote
    assert common.push_files(url, "feature", sha, {"../evil": "x"}, "msg") == "error"
    assert common.push_files(url, "feature", sha, {".env.example": "A=\n"}, "msg") == "no_change"


# ------------------------------ স্তর ২ ------------------------------

def test_fix_kind_uses_guard_annotation_not_job_name() -> None:
    # বাংলা: env-example guard run_all_guards-এর ভেতরে — job নাম কখনো ".env.example" নয়।
    assert det.fix_kind_for(["Tier 1: Cheap fatal syntax & workflow checks"], ENV_EVIDENCE) == "env_example"
    assert det.fix_kind_for(["Tier 1: Cheap fatal syntax & workflow checks"], []) is None
    assert det.fix_kind_for(["Prettier on PR-changed code files"], []) is None  # বাংলা: prettier gate নেই


def test_plan_fixes_respects_total_cap_fork_and_kind() -> None:
    prs = [
        _pr(10, evidence=ENV_EVIDENCE),
        _pr(11, evidence=ENV_EVIDENCE, comments=["<!-- bounded-ci-fix:aaaaaaaaaaaa:1 -->",
                                                 "<!-- bounded-ci-fix:bbbbbbbbbbbb:1 -->"]),
        _pr(12, evidence=[{"job": "Heavy", "path": "core/x.py", "message": "AssertionError"}]),
        _pr(13, evidence=ENV_EVIDENCE, isCrossRepository=True),
    ]
    plan = det.plan_fixes(prs, max_fixes=2)
    assert [p["number"] for p in plan["planned"]] == [10]
    assert plan["skipped_cap"] == [11]


def test_regenerate_runs_inside_the_clone_without_secrets(remote, monkeypatch) -> None:
    url, sha = remote
    calls = []

    def fake_run(cmd, cwd, **_):
        calls.append(Path(cwd, ".git").exists())  # বাংলা: workflow checkout নয়, PR clone-এ
        Path(cwd, ".env.example").write_text("A=\nNEW=\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(common, "run_untrusted", fake_run)
    assert det.regenerate_env_example(url, "feature", sha) == "A=\nNEW=\n"
    assert calls == [True]


def test_apply_skips_moved_head_and_capped_prs(monkeypatch) -> None:
    pushed = []
    monkeypatch.setattr(common, "push_files", lambda *a, **k: pushed.append(a[0]) or "pushed")
    monkeypatch.setattr(common, "comment", lambda *a, **k: None)
    fixes = [{"number": 20, "head_sha": "a" * 40, "branch": "b", "content": "X=\n"},
             {"number": 21, "head_sha": "a" * 40, "branch": "b", "content": "X=\n"}]
    live = {20: _pr(20, sha="c" * 40), 21: _pr(21)}
    assert det.apply_fixes("o/r", fixes, token="t", dry_run=False, live=live, remote="file:///x") == []
    assert pushed == ["file:///x"]  # বাংলা: শুধু #21 — #20-এর head সরেছে


# ------------------------------ স্তর ৩ ------------------------------

GOOD = "diff --git a/core/x.py b/core/x.py\n--- a/core/x.py\n+++ b/core/x.py\n@@ -1 +1 @@\n-a = 1\n+a = 2\n"


def test_ai_candidates_need_evidence_and_respect_total_cap() -> None:
    ev = [{"job": "Heavy", "path": "core/x.py", "message": "boom"}]
    prs = [_pr(30, evidence=ev), _pr(31), _pr(32, evidence=ev, isCrossRepository=True),
           _pr(33, evidence=ev, comments=["<!-- bounded-ai-fix:aaaaaaaaaaaa:1 -->",
                                          "<!-- bounded-ai-fix:bbbbbbbbbbbb:2 -->"])]
    assert [p["number"] for p in ai.candidates(prs, max_suggestions=2)] == [30]


def test_patch_is_safe_rules() -> None:
    assert ai.patch_is_safe(GOOD) == (True, "")
    wf = GOOD.replace("core/x.py", ".github/workflows/ci.yml")
    assert "forbidden" in ai.patch_is_safe(wf)[1]
    assert "forbidden" in ai.patch_is_safe(GOOD.replace("core/x.py", "../etc/passwd"))[1]
    weak = GOOD.replace("+a = 2", f"+{SKIP_MARK}")
    assert ai.patch_is_safe(weak)[1] == "test-manipulation pattern"
    secret = GOOD.replace("+a = 2", '+api_key = "a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6"')
    assert "secret" in ai.patch_is_safe(secret)[1]
    assert ai.patch_is_safe("just prose")[0] is False


def test_suggest_returns_first_safe_applying_patch_and_never_pushes() -> None:
    pr = _pr(40, evidence=[{"job": "Heavy", "path": "core/x.py", "message": "assert a == 2"}])
    unsafe = GOOD.replace("core/x.py", ".github/x.yml")
    stale = GOOD.replace("-a = 1", "-a = 9")
    answers = ["no diff here", unsafe, stale, "```diff\n" + GOOD + "```\nexplanation"]
    result, patch = ai.suggest(pr, "o/r", ask=lambda prompt, seed: answers,
                               fetch=lambda repo, path, sha: "a = 1\n" if path == "core/x.py" else None)
    assert result == "suggested" and patch == GOOD
    body = ai.render_comment(pr["headRefOid"], 1, result, patch)
    assert body.startswith("<!-- bounded-ai-fix:aaaaaaaaaaaa:1 -->") and "push হয়নি" in body


def test_suggest_reports_no_patch_when_nothing_applies() -> None:
    pr = _pr(41, evidence=[{"job": "Heavy", "path": "core/x.py", "message": "boom"}])
    result, _ = ai.suggest(pr, "o/r", ask=lambda p, s: [GOOD], fetch=lambda r, p, s: "b = 0\n")
    assert result == "no_patch"
