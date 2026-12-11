#!/usr/bin/env python3
"""বাংলা: হারানো owner-approval event-এর safety net (`owner_approval.py reconcile`)।

কেন: GitHub concurrency group-এ মাত্র একটি pending job থাকে; নতুনটা এলে পুরোনো pending বাতিল হয় —
`cancel-in-progress: false` হলেও। আগে approval job `pr-queue-refresh`-এ থাকায় অন্য queue job এলে Approve-এর
রান নীরবে বাতিল হতো (#2087): owner Approve করেছেন, তবু `hold:owner-review` থেকে যেত। `bundle()`-এর precheck-ও
এটা ধরে, কিন্তু শুধু প্রথম কয়েকটি skip-label-মুক্ত PR-এ, আর সেটাও একই lock-এ।

এখানে: সব held PR (alias লেবেলসহ), কোনো fold নয়; বর্তমান head-এ trusted guard-এর verified approval না পেলে
কিছুই নয় (fail-closed)। কখনো merge নয় — merge-এর কর্তৃপক্ষ এখনো trusted landing guard।
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Callable
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:  # বাংলা: package import (tests) ও script import (workflow) — দুটোতেই একই module
    from . import owner_approval as oa
except ImportError:
    import owner_approval as oa  # type: ignore[no-redef]

RELEASE_NOTE = ("✅ {approver} (org owner)-এর verified Approve এই head-এ আছে, কিন্তু approval-রানটা হারিয়ে "
                "গিয়েছিল (queue concurrency) — reconcile hold সরাল; PR queue-তে ফিরল।")


def held_prs(repo: str, api: oa.Gh) -> list[int]:
    """বাংলা: ক্যানন ও retired alias — দুই নামেই held open PR-এর নম্বর।"""
    numbers: set[int] = set()
    for name in oa._name_variants(oa.NEEDS_OWNER_REVIEW):
        for issue in api(f"repos/{repo}/issues?state=open&labels={quote(name, safe='')}&per_page=100",
                         check=False) or []:
            if isinstance(issue, dict) and "pull_request" in issue:
                numbers.add(int(issue["number"]))
    return sorted(numbers)


def reconcile(repo: str, *, api: oa.Gh = oa.gh, waker: Callable[[str], bool] | None = None, wake: bool = False,
              limit: int = 30) -> dict:
    report: dict[str, list[int]] = {"released": [], "waiting": [], "error": []}
    for number in held_prs(repo, api)[:limit]:
        try:
            pr = api(f"repos/{repo}/pulls/{number}")
            if pr.get("state") != "open" or pr.get("draft"):
                continue
            if str(((pr.get("head") or {}).get("repo") or {}).get("full_name") or "").lower() != repo.lower():
                continue
            approver = oa._current_approver(repo, number, pr, api)
            if not approver:
                report["waiting"].append(number)
                continue
            current = api(f"repos/{repo}/pulls/{number}")
            if ((current.get("head") or {}).get("sha") != (pr.get("head") or {}).get("sha")
                    or current.get("state") != "open"):
                report["error"].append(number)  # বাংলা: প্রমাণের মাঝে head বদলেছে — পরের রানে আবার যাচাই
                continue
            oa._delete_label(api, repo, number, oa.NEEDS_OWNER_REVIEW)
            api("-X", "POST", f"repos/{repo}/issues/{number}/comments", check=False,
                payload={"body": RELEASE_NOTE.format(approver=approver)})
            report["released"].append(number)
        except Exception as exc:  # noqa: BLE001 - একটির প্রমাণ-ব্যর্থতা বাকিদের থামাবে না; সেটি hold-এই থাকে
            print(f"::warning::owner reconcile #{number}: {type(exc).__name__}")
            report["error"].append(number)
    if report["released"] or wake:
        report["woke"] = [1] if (waker or oa._wake_rank1)(repo) else []
    print(f"::notice::owner reconcile {json.dumps(report)}")
    return report
