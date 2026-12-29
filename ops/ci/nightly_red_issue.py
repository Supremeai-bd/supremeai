#!/usr/bin/env python3
"""Keep ONE tracking issue in sync with the nightly full-suite ratchet (#2094 follow-up).

বাংলা: nightly full-suite (core + gateway + **tests/**, tests/ci-সহ) প্রতি রাতে চলে, কিন্তু লাল হলে কেউ জানত না —
#2117-এর পর দুটি tests/ci contract test ভেঙে ছিল, nightly লাল ছিল, তবু চোখে পড়েনি। এখন:

* gate লাল (নতুন regression) → একটিই issue খোলা/হালনাগাদ (একই title; নতুন issue-র স্তূপ নয়) — test-তালিকা + run link।
* gate সবুজ → সেই issue খোলা থাকলে comment দিয়ে বন্ধ।
* report না থাকলে (gate চলেইনি) কিছুই নয় — অনুমান নয়। কখনো code/label/merge নয়।
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

TITLE = "Nightly full-suite ratchet: new red tests"
MARKER = "<!-- nightly-red-tests -->"
MAX_LISTED = 40
Api = Callable[..., Any]


def regressions(report: Path) -> list[str] | None:
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    items = data.get("regression") if isinstance(data, dict) else None
    return sorted(str(x) for x in items) if isinstance(items, list) else None


def body(tests: list[str], run_url: str) -> str:
    shown = "\n".join(f"- `{t}`" for t in tests[:MAX_LISTED])
    more = f"\n- … আরও {len(tests) - MAX_LISTED}টি" if len(tests) > MAX_LISTED else ""
    return (f"{MARKER}\n❌ Nightly full-suite ratchet-এ **{len(tests)}টি নতুন লাল test** (known-red baseline/flaky-এর বাইরে)।\n\n"
            f"{shown}{more}\n\nRun: {run_url}\n\n"
            "করণীয়: কারণ খুঁজে ঠিক করুন (skip/delete নয়)। nightly সবুজ হলে এই issue নিজেই বন্ধ হবে।")


def sync(repo: str, tests: list[str] | None, run_url: str, *, api: Api) -> str:
    if tests is None:
        return "no_report"
    query = f'repo:{repo} is:issue is:open in:title "{TITLE}"'
    found = api(f"search/issues?q={quote(query, safe='')}")
    issue = next((i for i in (found or {}).get("items") or [] if i.get("title") == TITLE), None)
    if not tests:
        if issue:
            api("-X", "POST", f"repos/{repo}/issues/{issue['number']}/comments",
                payload={"body": f"✅ Nightly full-suite আবার সবুজ (নতুন লাল নেই) — বন্ধ করা হলো। Run: {run_url}"})
            api("-X", "PATCH", f"repos/{repo}/issues/{issue['number']}", payload={"state": "closed"})
            return "closed"
        return "green"
    if issue:
        api("-X", "PATCH", f"repos/{repo}/issues/{issue['number']}", payload={"body": body(tests, run_url)})
        return "updated"
    api("-X", "POST", f"repos/{repo}/issues", payload={"title": TITLE, "body": body(tests, run_url)})
    return "opened"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
    parser.add_argument("--report", type=Path, required=True, help="full_suite_ratchet_gate --write-flaky-report JSON")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    dest = sys.stderr if args.json else sys.stdout
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from gh_transport import owner_api  # noqa: E402 - standalone sibling import

        action = sync(args.repo, regressions(args.report), args.run_url, api=owner_api)
        print(f"nightly red issue: {action}", file=dest)
        if args.json:
            print(json.dumps({"repo": args.repo, "action": action,
                              "report": str(args.report)}, ensure_ascii=False, indent=2))
    except Exception as exc:  # noqa: BLE001 - reporting only; never changes the gate verdict
        print(f"::warning::nightly red issue sync skipped ({type(exc).__name__})", file=dest)
        if args.json:
            print(json.dumps({"repo": args.repo, "action": "skipped",
                              "error_type": type(exc).__name__}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
