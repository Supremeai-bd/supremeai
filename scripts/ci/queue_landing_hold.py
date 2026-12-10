"""বাংলা (#2046): parallel CI-তে সবুজ কিন্তু Rank 1-এর অপেক্ষায় আটকে থাকা PR-এর landing gate জাগানো।

Rank-1 নয় এমন সুস্থ PR আগেভাগে full CI পায়; `Rank-1 Landing Gate` তখন merge আটকে রাখে। PR Rank 1-এ
উঠলে পুরো CI আবার নয় — শুধু gate job rerun (dependent `Merge Verified PR`-সহ); gate এবার live Rank 1
দেখে serialized landing-এ merge করে। `sync_pr_queue_labels.wake_waiting_eligible_prs` এটি ডাকে।
"""
from __future__ import annotations

import re
import subprocess  # nosec B404 - static list-argv gh invocation only
from typing import Any

LANDING_GATE_CHECK = "Rank-1 Landing Gate"


def held_landing_job(checks: list[dict[str, Any]]) -> tuple[str, str] | None:
    """CI সবুজ কিন্তু Rank 1 না থাকায় landing gate merge আটকেছিল → (run_id, gate job_id)।"""
    by_name = {str(c.get("name") or ""): c for c in checks}
    gate = by_name.get(LANDING_GATE_CHECK) or {}
    verdicts = {name: str((by_name.get(name) or {}).get("conclusion") or "").upper()
                for name in ("PR Verification", "PR Landing Decision", "Merge Verified PR")}
    match = re.search(r"/actions/runs/(\d+)/job/(\d+)", str(gate.get("detailsUrl") or ""))
    if (match and str(gate.get("conclusion") or "").upper() == "SUCCESS"
            and verdicts["PR Verification"] == verdicts["PR Landing Decision"] == "SUCCESS"
            and verdicts["Merge Verified PR"] in {"SKIPPED", "SUCCESS"}):
        return match.group(1), match.group(2)
    return None


def rerun_held_landing(repo: str, pr_num: int, checks: list[dict[str, Any]], dry: bool) -> bool:
    """আটকে থাকা gate job থাকলে rerun করে True; নইলে False (caller সাধারণ wake পথে যায়)।"""
    held = held_landing_job(checks)
    if not held:
        return False
    run_id, job_id = held
    if not dry:
        subprocess.check_call(  # nosec B603 B607 - static list-argv gh invocation, shell=False
            ["gh", "run", "rerun", run_id, "--job", job_id, "--repo", f"Supremeai-bd/{repo}"],
            stdout=subprocess.DEVNULL, timeout=20,
        )
    print(f"::notice::Auto-wake: Rank-1 PR {repo}#{pr_num} (run {run_id}) সবুজ ছিল — landing gate rerun → merge।")
    return True
