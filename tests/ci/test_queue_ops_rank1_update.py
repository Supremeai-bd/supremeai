"""বাংলা (P5): main push-এ live Rank-1 update এখন queue ops job-এর প্রথম কাজ (label sync-এর আগে)।"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from workflow_split_support import unified_jobs  # noqa: E402 — unified umbrella + _ci-*.yml অংশ (একই রান)

JOBS = unified_jobs()


def test_auto_update_skips_a_closed_live_target(tmp_path):
    """বাংলা (P5): live target ততক্ষণে বন্ধ/merged হলে update নয় (state OPEN না হলে খালি তালিকা)।"""
    step = next(st for st in JOBS["auto-update-open-prs"]["steps"]
                if st.get("name") == "Update only selected Rank-1 PR branch with latest main")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    calls = tmp_path / "gh.jsonl"
    fakes = {
        "python3": f"#!{sys.executable}\n" + '''import os, sys
if any(a.endswith("sync_pr_queue_labels.py") for a in sys.argv):
    print("supremeai#3")
else:
    os.execv(sys.executable, [sys.executable, *sys.argv[1:]])
''',
        "gh": f"#!{sys.executable}\n" + '''import os, sys, json
with open(os.environ["CALLS"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1:3] == ["pr", "view"]:
    print(json.dumps({"number": 3, "state": "MERGED", "headRefOid": "a" * 40, "mergeStateStatus": "BEHIND"}))
''',
        "sleep": "#!/bin/sh\nexit 0\n",
    }
    for name, text in fakes.items():
        (bindir / name).write_text(text)
        (bindir / name).chmod(0o755)
    env = {**os.environ, "PATH": str(bindir) + os.pathsep + os.environ["PATH"], "CALLS": str(calls),
           "REPO": "Supremeai-bd/supremeai", "GH_TOKEN": "offline-fixture"}
    result = subprocess.run(["bash", "-c", step["run"]], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    history = [json.loads(line) for line in calls.read_text().splitlines()]
    assert ["pr", "view"] == history[0][:2]
    assert not any(c[:2] == ["pr", "update-branch"] for c in history)


def test_any_red_required_verdict_resyncs_the_queue_so_rank1_never_sticks():
    """বাংলা (#2040): Landing Decision লাল কিন্তু PR পরের main push পর্যন্ত Rank 1-এ — queue থেমে ছিল।"""
    job = JOBS["sync-needs-fix-on-heavy-fail"]
    assert {"verify-pr", "ai-evaluate-and-approve", "codeql", "render-heavy-gate-fallback"} <= set(job["needs"])
    assert job["if"].startswith("always()") and "'failure'" in job["if"]
    assert "sync_pr_queue_labels.py --live-queue" in job["steps"][-1]["run"]
