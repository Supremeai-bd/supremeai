"""Rank-1 labeled waker touches only landable (pull_request) runs.

বাংলা (#2024): শুধু pull_request-event unified run land করে। labeled waker আগে event-নির্বিশেষে সর্বশেষ
run দেখত — চলমান workflow_dispatch-কে "already running" ধরত, তার rerun করত, বা নতুন dispatch করত;
কোনোটাই merge করে না। আসল workflow shell চালানো হয়, gh সম্পূর্ণ offline fixture।
"""

from __future__ import annotations

from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


@pytest.mark.parametrize("runs,expected", [
    ([], ["WARN"]),
    ([{"id": 51, "status": "completed", "conclusion": "success"}], ["rerun 51"]),
    ([{"id": 52, "status": "in_progress", "conclusion": None}], []),
    ([{"id": 53, "status": "completed", "conclusion": "failure"}], []),
])
def test_labeled_waker_shell_only_touches_pull_request_runs(tmp_path, runs, expected):
    """বাংলা: আসল workflow shell, offline gh fixture — query pull_request-এ সীমিত, কখনো dispatch নয়।"""
    import json
    import os
    import subprocess
    import sys

    import yaml

    job = yaml.safe_load((WORKFLOWS / "pr-queue-controller.yml").read_text())["jobs"]["wake-rank1-on-labeled"]
    step = job["steps"][0]
    log = tmp_path / "calls"
    fake = tmp_path / "gh"
    fake.write_text("#!" + sys.executable + "\n"
                    "import os, sys\n"
                    "a=sys.argv[1:]\n"
                    "log=open(os.environ['CALL_LOG'],'a')\n"
                    "if a[:1]==['api']:\n"
                    "    assert '&event=pull_request&' in a[1], a\n"
                    "    print(os.environ['RUNS'])\n"
                    "elif a[:2]==['run','rerun']: log.write('rerun '+a[2]+'\\n')\n"
                    "else: log.write('UNEXPECTED '+' '.join(a)+'\\n')\n")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CALL_LOG": str(log),
           "RUNS": json.dumps({"workflow_runs": runs}), "REPO": "fixture/repo", "PR_NUMBER": "9",
           "HEAD_SHA": "a" * 40, "GH_TOKEN": "x"}
    assert set(step["env"]) == {"GH_TOKEN", "REPO", "PR_NUMBER", "HEAD_SHA"}
    out = subprocess.run(["bash", "-c", step["run"]], env=env, capture_output=True, text=True, check=True).stdout
    calls = log.read_text().split("\n")[:-1] if log.exists() else []
    if expected == ["WARN"]:
        assert calls == [] and "cannot land" in out
    else:
        assert calls == expected
