"""Semantic-verifier verdict cache (#2220 phase 1): reuse an approval only for the same PR-own diff."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import yaml

from scripts.ci import semantic_verdict_cache as cache

ROOT = Path(__file__).resolve().parents[2]
REPO = "Supremeai-bd/supremeai"
DIFF = "diff --git a/core/security/a.py b/core/security/a.py\n@@ -1,2 +1,3 @@\n ctx\n+new_line()\n-old_line()\n"


class FakeGh:
    def __init__(self, comments=None, rc=0):
        self.comments = comments or []
        self.rc = rc
        self.calls: list[list[str]] = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        out = json.dumps(self.comments) if cmd[-1].endswith("comments?per_page=100") else "{}"
        return subprocess.CompletedProcess(cmd, self.rc, out, "")


def _stored(fp, *, login=cache.BOT_LOGIN, approved=True):
    data = json.dumps({"fp": fp, "approved": approved})
    return {"id": 3, "user": {"login": login}, "body": f"<!-- {cache.MARKER} {data} -->\nx"}


def test_fingerprint_ignores_hunk_offsets_but_not_patch_files_or_prompt():
    fp = cache.fingerprint(DIFF, ["core/security/a.py"], "v2")
    assert fp == cache.fingerprint(DIFF.replace("@@ -1,2 +1,3 @@", "@@ -40,2 +41,3 @@"), ["core/security/a.py"], "v2")
    assert fp != cache.fingerprint(DIFF.replace("new_line", "other"), ["core/security/a.py"], "v2")
    assert fp != cache.fingerprint(DIFF, ["core/security/a.py", "core/db.py"], "v2")
    assert fp != cache.fingerprint(DIFF, ["core/security/a.py"], "v3")


def test_lookup_reuses_only_a_bot_written_approval_for_the_same_fingerprint():
    fp = cache.fingerprint(DIFF, ["core/security/a.py"], "v2")
    assert cache.lookup(REPO, "5", fp, FakeGh([_stored(fp)]))["approved"] is True
    assert cache.lookup(REPO, "5", fp, FakeGh([_stored(fp, login="mallory")])) is None  # জাল মন্তব্য
    assert cache.lookup(REPO, "5", fp, FakeGh([_stored(fp, approved=False)])) is None
    assert cache.lookup(REPO, "5", fp, FakeGh([_stored("other")])) is None
    assert cache.lookup(REPO, "5", fp, FakeGh([_stored(fp)], rc=1)) is None  # পড়া ব্যর্থ = miss
    broken = {"id": 3, "user": {"login": cache.BOT_LOGIN}, "body": f"<!-- {cache.MARKER} {{nope}} -->"}
    assert cache.lookup(REPO, "5", fp, FakeGh([broken])) is None


def test_store_writes_only_approvals_and_updates_one_comment():
    gh = FakeGh()
    assert cache.store(REPO, "5", "fp1", {"approved": False}, gh) is False and not gh.calls
    assert cache.store(REPO, "5", "fp1", {"approved": True, "votes": ["a"]}, gh) is True
    assert gh.calls[-1][:4] == ["gh", "api", "-X", "POST"]
    gh = FakeGh([_stored("fp0")])
    assert cache.store(REPO, "5", "fp1", {"approved": True}, gh) is True
    assert gh.calls[-1][3:5] == ["PATCH", f"repos/{REPO}/issues/comments/3"]
    body = gh.calls[-1][-1].removeprefix("body=")
    assert cache.lookup(REPO, "5", "fp1", FakeGh([{"id": 3, "user": {"login": cache.BOT_LOGIN}, "body": body}]))


def test_guardian_stays_read_only_and_a_secret_free_job_records_the_cache():
    jobs = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))["jobs"]
    guardian = jobs["guardian-preflight"]
    assert set(guardian["permissions"].values()) == {"read"}
    assert guardian["outputs"]["semantic_cache_fp"] == "${{ steps.semantic-gate.outputs.semantic_cache_fp }}"
    record = jobs["semantic-cache-record"]
    assert record["needs"] == ["resolve-execution-tier", "guardian-preflight"] and record["continue-on-error"] is True
    assert record["permissions"] == {"contents": "read", "issues": "write"}
    assert "semantic_cache_fp != ''" in record["if"] and "result == 'success'" in record["if"]
    checkout = record["steps"][0]["with"]
    assert checkout["ref"] == "${{ needs.resolve-execution-tier.outputs.pr_base_sha }}" and checkout["persist-credentials"] is False
    assert "secrets." not in json.dumps(record)  # বাংলা: এখানে কোনো secret নেই
    assert "semantic_verdict_cache.py store" in record["steps"][-1]["run"]
    # বাংলা: advisory — শুধু observer (warning-summary) এর ওপর নির্ভর করে, কোনো gate নয়।
    dependents = {name for name, job in jobs.items() if "semantic-cache-record" in (job.get("needs") or [])}
    assert dependents == {"warning-summary"}


def test_cli_store_rejects_malformed_input_and_stores_valid_fp(monkeypatch):
    calls = []
    monkeypatch.setattr(cache, "store", lambda *a: calls.append(a) or True)
    assert cache.main(["store", "--repo", REPO, "--pr", "5", "--fp", "not-hex"]) == 0 and not calls
    assert cache.main(["store", "--repo", REPO, "--pr", "x", "--fp", "a" * 32]) == 0 and not calls
    assert cache.main(["store", "--repo", REPO, "--pr", "5", "--fp", "a" * 32]) == 0
    assert calls and calls[0][:4] == (REPO, "5", "a" * 32, {"approved": True})


def _verifier(monkeypatch, comments, verdict):
    from scripts.ci import ai_semantic_pr_verifier as ver

    gh = FakeGh(comments)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setattr(ver.shutil, "which", lambda _name: "/usr/bin/gh")
    monkeypatch.setattr(ver, "get_pr_files", lambda _pr: ["core/security/a.py"])
    monkeypatch.setattr(ver, "get_diff_text", lambda *_a, **_k: DIFF)
    monkeypatch.setattr(ver, "run_cmd", gh)
    llm: list[int] = []
    monkeypatch.setattr(ver, "run_semantic_verification", lambda *a, **k: llm.append(1) or verdict)
    monkeypatch.setattr(ver.sys, "argv", ["ai_semantic_pr_verifier.py", "--pr", "5"])
    return ver, gh, llm


def test_verifier_reuses_cached_approval_without_llm(monkeypatch):
    fp = cache.fingerprint(DIFF, ["core/security/a.py"], "2026-12-03.v2")
    ver, _gh, llm = _verifier(monkeypatch, [_stored(fp)], {"approved": False})
    assert ver.PROMPT_VERSION == "2026-12-03.v2"
    assert ver.main() == 0 and not llm


def test_verifier_miss_runs_llm_and_exports_only_an_approval(monkeypatch, tmp_path, capsys):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    ver, gh, llm = _verifier(monkeypatch, [], {"approved": True, "summary": "::set-output name=x::y"})
    assert ver.main() == 0 and llm == [1]
    fp = cache.fingerprint(DIFF, ["core/security/a.py"], ver.PROMPT_VERSION)
    assert out.read_text() == f"semantic_cache_fp={fp}\n"
    assert not any("-X" in call for call in gh.calls)  # বাংলা: guardian নিজে কখনো লেখে না
    printed = capsys.readouterr().out
    token = printed.split("::stop-commands::", 1)[1].split("\n", 1)[0]
    assert printed.index("::stop-commands::") < printed.index("::set-output") < printed.index(f"::{token}::")
    out.write_text("")
    ver, gh, llm = _verifier(monkeypatch, [], {"approved": False, "confidence": "low"})
    assert ver.main() == 1 and llm == [1] and out.read_text() == ""
