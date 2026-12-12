"""CI-failed PR-এ rerun শুধু কারণ থাকলে (owner, ২০২৬-১২-১১): নতুন PR commit বা ফল বদলাতে পারে এমন main পরিবর্তন।"""

from __future__ import annotations

import base64
import importlib.util
import json
from pathlib import Path

import pytest

from scripts.ci import failed_pr_retry as fr

ROOT = Path(__file__).resolve().parents[2]
REPO = "Supremeai-bd/supremeai"
HEAD, MAIN = "a" * 40, "c" * 40


def _api(main_files, pr_files, contents=None, annotations=()):
    contents = contents or {}

    def api(path):
        if path.startswith(f"repos/{REPO}/compare/{HEAD}...{MAIN}"):
            return {"files": [{"filename": f, "status": "modified"} for f in main_files]}
        if path.startswith(f"repos/{REPO}/compare/{MAIN}...{HEAD}"):
            return {"files": [{"filename": f, "status": "modified"} for f in pr_files]}
        if "/check-runs?" in path:
            return {"check_runs": [{"id": 9, "conclusion": "failure"}, {"id": 8, "conclusion": "success"}]}
        if path.endswith("/check-runs/9/annotations?per_page=50"):
            return [{"path": p} for p in annotations]
        if "/contents/" in path:
            name = path.split("/contents/", 1)[1].split("?", 1)[0]
            return {"encoding": "base64", "content": base64.b64encode(contents.get(name, "x = 1\n").encode()).decode()}
        raise AssertionError(path)
    return api


@pytest.mark.parametrize("main_files,pr_files,contents,annotations,retry,why", [
    ([], ["core/a.py"], {}, (), False, "main_unchanged"),
    (["docs/x.md", "gateway/y.py"], ["core/a.py"], {}, (), False, "no_relevant_main_change"),
    # বাংলা: শুধু CI ফোল্ডার ছোঁয়া একা কারণ নয় (#2129-এর মতো প্রতি merge-এ rerun বন্ধ)
    (["scripts/ci/other_guard.py", ".github/workflows/x.yml"], ["core/a.py"], {}, (), False, "no_relevant_main_change"),
    (["core/a.py"], ["core/a.py"], {}, (), True, "overlap:core/a.py"),
    (["requirements.txt"], ["core/a.py"], {}, (), True, "env:requirements.txt"),
    (["tests/test_b.py"], ["core/a.py"], {}, ("tests/test_b.py",), True, "failure_path:tests/test_b.py"),
    (["core/dep.py"], ["core/a.py"], {"core/a.py": "from core.dep import thing\n"}, (), True, "import:"),
    (["scripts/ci/run_all_guards.py"], ["scripts/ci/new_guard.py"],
     {"scripts/ci/run_all_guards.py": "GUARDS = ['scripts/ci/new_guard.py']\n"}, (), True, "reference:"),
])
def test_retry_only_when_main_could_change_the_result(main_files, pr_files, contents, annotations, retry, why):
    ok, reason = fr.retry_reason(REPO, HEAD, MAIN, api=_api(main_files, pr_files, contents, annotations))
    assert ok is retry and reason.startswith(why), reason


def test_missing_evidence_keeps_the_old_retry_so_no_pr_is_stuck():
    def api(path):
        raise OSError("api down")
    assert fr.retry_reason(REPO, HEAD, MAIN, api=api) == (True, "evidence_unavailable:OSError")
    big = _api([f"m/{i}.py" for i in range(300)], ["core/a.py"])
    assert fr.retry_reason(REPO, HEAD, MAIN, api=big)[1].startswith("unproven:")


def test_registry_that_names_the_pr_file_is_a_reason():
    api = _api(["config/guard_inventory_register.json"], ["scripts/ci/new_guard.py"],
               {"config/guard_inventory_register.json": '{"scripts/ci/new_guard.py": "x"}'})
    assert fr.retry_reason(REPO, HEAD, MAIN, api=api)[1].startswith("reference:")


def test_reuse_keeps_the_shared_rule_by_default():
    """বাংলা: `shared_rule` ফ্ল্যাগের চুক্তি — default-এ shared path FULL, বন্ধ করলে আর নয়।

    (#2094 C) fixture path এখন গেট-কোর (`scripts/ci/x_guard.py`), কারণ prefix সংকুচিত
    হওয়ার পর সাধারণ `scripts/ci/x.py` আর shared নয় — এই টেস্টটি ফ্ল্যাগের আচরণ যাচাই করে,
    কোনো নির্দিষ্ট নামের শ্রেণিবিন্যাস নয়।
    """
    files = [{"filename": "scripts/ci/x_guard.py", "status": "modified"}]
    pr = [{"filename": "core/a.py", "status": "modified"}]
    assert fr.reuse.classify(pr, files, {"core/a.py": "", "scripts/ci/x_guard.py": ""})[0] is False
    assert fr.reuse.classify(pr, files, {"core/a.py": "", "scripts/ci/x_guard.py": ""}, shared_rule=False)[0] is True


def test_non_gate_script_no_longer_trips_the_shared_rule():
    """বাংলা (#2094 C): গেট-কোর নয় এমন স্ক্রিপ্ট default নিয়মে আর shared নয়।"""
    files = [{"filename": "scripts/ci/x.py", "status": "modified"}]
    pr = [{"filename": "core/a.py", "status": "modified"}]
    assert fr.reuse.classify(pr, files, {"core/a.py": "", "scripts/ci/x.py": ""})[0] is True


def test_stale_ci_recovery_skips_update_without_a_reason(monkeypatch):
    spec = importlib.util.spec_from_file_location("sync_labels_retry", ROOT / "scripts/ci/sync_pr_queue_labels.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    pr = {"state": "open", "draft": False, "mergeable": True, "labels": [{"name": "hold:ci-failed"}],
          "head": {"sha": HEAD, "repo": {"full_name": REPO}}, "base": {"ref": "main", "sha": "b" * 40}}
    writes = []

    def gh(args):
        if "--method" in args:
            writes.append(args)
            return "{}"
        if "/issues?" in args[1]:
            return json.dumps([{"number": 7, "pull_request": {}}])
        if "/git/ref/" in args[1]:
            return MAIN
        if args[1] == f"repos/{REPO}/compare/{HEAD}...{MAIN}":
            return json.dumps({"ahead_by": 3})
        if "/compare/" in args[1] or "/contents/" in args[1] or "check-runs" in args[1]:
            return json.dumps(_api(["docs/x.md"], ["core/a.py"])(args[1]))
        return json.dumps(pr)

    monkeypatch.setattr(m, "_gh", gh)
    assert m.recover_stale_ci("supremeai") == 0 and writes == []
