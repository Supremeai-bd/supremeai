#!/usr/bin/env python3
"""Deploy Reconciliation (issue #2342) — live-render SHA বনাম main HEAD মিলিয়ে মিসড ডিপ্লয় ধরে।

সমস্যা (forensics #2342): per-push delta planning বাতিল হওয়া run-এর delta হারায়;
superseded-run guard চলমান main run বাতিল করে (mcp ডিপ্লয়ই হতো না); CD `needs` পূর্ণ
CI chain; unregistered `RENDER_*_SERVICE_ID` নীরবে খালি ম্যাট্রিক্স দেয়। কোনো
reconciliation ছিল না — তাই লাইভ সার্ভিস সর্বশেষ main SHA-তে না থাকলেও কেউ জানত না।

এই স্ক্রিপ্ট প্রতিটি রেজিস্ট্রি-সার্ভিসের জন্য Render-এর সর্বশেষ ডিপ্লয়ের commit
(live SHA) থেকে HEAD পর্যন্ত git উইন্ডো দেখে সিদ্ধান্ত নেয়:

    in-sync      লাইভ ডিপ্লয় HEAD (বা উইন্ডোতে ওই সার্ভিসের কোনো টাচ নেই)
    missed       লাইভ SHA-এর পরে ওই সার্ভিসের watch_paths টাচ করা কমিট আছে
    no-deploy-yet  সার্ভিসের কোনো ডিপ্লয়ই নেই
    in-progress  সর্বশেষ ডিপ্লয় এখনো building (loop-guard: apply স্কিপ)
    unknown      লাইভ SHA git-এ নেই (fork/force-push/পুরনো শাখা) — ফেইল-লাউড

`--apply` শুধু **রিডিপ্লয়** করে: একটাই dispatch —
`gh workflow run unified-pipeline.yml --ref main -f target_service=<csv> -f force_deploy=true`
(rollback_service কখনো নয়; ci-runner বাদ; প্রতি ইনভোকেশনে সর্বোচ্চ এক dispatch)।
`--advisory` হলে ব্যর্থতাও non-fatal (PR lane-এর জন্য)।

ব্যবহার:
    python3 scripts/ci/reconcile_deploy_ledger.py --check [--targets core,mcp] [--json]
    python3 scripts/ci/reconcile_deploy_ledger.py --check --apply
    python3 scripts/ci/reconcile_deploy_ledger.py --check --advisory   # PR lane
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import logging
import os
import re
import subprocess
import sys
from typing import Any

if __package__:
    from .plan_render_deploys import TOPOLOGY_FILES, render_services, resolve_service_id
    from .render_trigger_deploy import (
        RenderApiError,
        RenderClient,
        deploy_commit,
        deploy_record,
    )
else:
    from plan_render_deploys import TOPOLOGY_FILES, render_services, resolve_service_id
    from render_trigger_deploy import (
        RenderApiError,
        RenderClient,
        deploy_commit,
        deploy_record,
    )

# লুপ-গার্ড: এই স্টেটগুলোতে থাকলে নতুন force-deploy নয় — বর্তমান ডিপ্লয় শেষ হওয়ার অপেক্ষা।
IN_PROGRESS_STATES = {"build_in_progress", "update_in_progress", "queued"}
# ci-runner কখনো reconcile-এর লক্ষ্য নয় (গার্ডরেইল #4: runner ডিপ্লয় আলাদা ধারা)।
EXCLUDED_SERVICES = {"ci_runner", "ci-runner", "runner"}

_logger = logging.getLogger(__name__)

# CodeQL barriers (প্রমাণিত): network/CLI-নিয়ন্ত্রিত ডেটা subprocess argv-তে যাওয়ার আগে
# কঠোর অনুমোদন-তালিকা যাচাই; ক্লায়েন্ট-মুখী লগে শুধু type(exc).__name__ — বিস্তারিত
# শুধু _logger.warning-এ (clear-text/stack-trace ব্যারিয়ার)।
_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_TARGET_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _safe_sha(value: str) -> str:
    """git argv-তে যাওয়ার আগে SHA অবশ্যই হেক্স — অন্যথায় ValueError (taint barrier)।"""
    if not _SHA_RE.fullmatch(value or ""):
        raise ValueError(f"অবৈধ SHA বিন্যাস ({type(value).__name__})")
    return value


def _safe_target(name: str) -> str:
    """gh workflow argv-তে যাওয়ার আগে সার্ভিস-নাম অনুমোদিত বর্ণমালা — নাহলে ValueError।"""
    if not _TARGET_RE.fullmatch(name or ""):
        raise ValueError(f"অবৈধ সার্ভিস নাম ({type(name).__name__})")
    return name


def match_watch(spec: dict, path: str) -> bool:
    """path কি এই সার্ভিসের ডিপ্লয় ট্রিগার করার মতো টাচ? (plan_render_deploys-এর মিল নীতি)"""
    if path in TOPOLOGY_FILES:
        return True
    if not any(fnmatch.fnmatchcase(path, pattern) for pattern in spec.get("watch_paths", ())):
        return False
    return not any(fnmatch.fnmatchcase(path, pattern) for pattern in spec.get("exclude_paths", ()))


def _parse_window(stdout: str) -> list[tuple[str, list[str]]]:
    """`git log --name-only --format=commit:%H` আউটপুট → [(sha, [files])] (একক পার্সার)।"""
    window: list[tuple[str, list[str]]] = []
    sha: str | None = None
    files: list[str] = []
    for line in stdout.splitlines():
        if line.startswith("commit:"):
            if sha is not None:
                window.append((sha, files))
            sha, files = line[len("commit:"):], []
        elif line.strip() and sha is not None:
            files.append(line.strip())
    if sha is not None:
        window.append((sha, files))
    return window


def git_log_window(live_sha: str, head: str = "HEAD") -> list[tuple[str, list[str]]]:
    """(live_sha..head] উইন্ডোর প্রতি কমিটের (sha, changed files)। live_sha অজানা হলে ValueError।"""
    _safe_sha(live_sha)  # taint barrier: API-নিয়ন্ত্রিত SHA যাচাই ছাড়া git argv-তে নয়
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", head or ""):
        raise ValueError(f"অবৈধ head ref ({type(head).__name__})")
    try:
        subprocess.run(
            ["git", "cat-file", "-e", f"{live_sha}^{{commit}}"],
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"live SHA {live_sha[:12]} git-এ নেই (unknown)") from exc
    proc = subprocess.run(
        ["git", "log", "--name-only", "--format=commit:%H", f"{live_sha}..{head}"],
        check=True,
        capture_output=True,
        text=True,
    )
    return _parse_window(proc.stdout)


def latest_deploy(client: RenderClient, service_id: str) -> dict:
    records = client.list_deploys(service_id=service_id, limit=1)
    if not records:
        return {}
    return deploy_record(records[0])


def decide_service(
    spec: dict,
    live: dict,
    window: list[tuple[str, list[str]]],
) -> tuple[str, list[str]]:
    """(status, touching_shas) — বিশুদ্ধ সিদ্ধান্ত ফাংশন (টেস্টযোগ্য)।"""
    if not live:
        return "no-deploy-yet", [sha for sha, files in window if any(match_watch(spec, f) for f in files)]
    if live.get("status") in IN_PROGRESS_STATES:
        return "in-progress", []
    touching = [sha for sha, files in window if any(match_watch(spec, f) for f in files)]
    if touching:
        return "missed", touching
    return "in-sync", []


def reconcile(
    targets: list[str] | None,
    *,
    apply: bool,
    head: str = "HEAD",
    client: RenderClient | None = None,
    gh_runner: Any = None,
) -> tuple[int, list[dict], str]:
    """(exit_code, rows, report_text)। rows প্রতি সার্ভিসের সিদ্ধান্ত + কারণ।"""
    services = render_services()
    chosen = targets or [n for n in services if n not in EXCLUDED_SERVICES]
    chosen = [n for n in chosen if n not in EXCLUDED_SERVICES]

    api_keys: dict[str, RenderClient] = {}
    rows: list[dict] = []
    missed_now: list[str] = []
    unknown: list[str] = []
    report: list[str] = []

    for name in chosen:
        spec = services.get(name)
        if spec is None:
            rows.append({"service": name, "status": "unknown", "detail": "রেজিস্ট্রিতে নেই"})
            unknown.append(name)
            continue
        try:
            service_id = resolve_service_id(spec)
        except Exception as exc:  # noqa: BLE001 — ফেইল-লাউড বার্তা সহ
            _logger.warning("reconcile service-id error: %s", exc)  # বিস্তারিত শুধু লগে
            rows.append({"service": name, "status": "unknown", "detail": f"service-id: {type(exc).__name__}"})
            unknown.append(name)
            continue
        key_env = spec.get("canonical_api_key_env", "RENDER_API_KEY")
        api_key = os.environ.get(key_env) or os.environ.get("RENDER_API_KEY")
        if not api_key:
            rows.append({"service": name, "status": "unknown", "detail": f"{key_env}/RENDER_API_KEY নেই"})
            unknown.append(name)
            continue
        if key_env not in api_keys:
            api_keys[key_env] = client or RenderClient(api_key)
        render = api_keys[key_env]
        try:
            live = latest_deploy(render, service_id)
        except RenderApiError as exc:
            _logger.warning("reconcile api error: %s", exc)  # বিস্তারিত শুধু লগে (clear-text ব্যারিয়ার)
            rows.append({"service": name, "status": "unknown", "detail": f"api: {type(exc).__name__}"})
            unknown.append(name)
            continue
        live_sha = deploy_commit(live) or ""
        # CodeQL barrier (প্রমাণিত: render_deploy_attestation-এর নীতি): API-নিয়ন্ত্রিত
        # SHA রিপোর্ট/লগ-সিংকে যাওয়ার আগে inline `re.fullmatch` guard ছাড়া নয় —
        # interprocedural যাচাই sanitizer হিসেবে গণ্য হয় না।
        if live_sha and not re.fullmatch(r"[0-9a-f]{7,40}", live_sha):
            rows.append({"service": name, "status": "unknown", "detail": "অবৈধ live SHA বিন্যাস"})
            unknown.append(name)
            continue
        try:
            window = git_log_window(live_sha, head) if live_sha else git_log_window_all(head)
        except ValueError as exc:
            rows.append({"service": name, "status": "unknown", "detail": str(exc)})
            unknown.append(name)
            continue
        status, touching = decide_service(spec, live, window)
        rows.append(
            {
                "service": name,
                "status": status,
                "live_sha": live_sha[:12] or "-",
                "missed_at": [sha[:12] for sha in touching],
                "detail": "",
            }
        )
        if status == "missed":
            missed_now.append(name)
            report.append(f"missed: {name} (missed at {touching[-1][:12]})")
        elif status == "no-deploy-yet":
            missed_now.append(name)
            report.append(f"missed: {name} (no-deploy-yet)")
        elif status == "in-progress":
            report.append(f"in-progress: {name} (loop-guard: বর্তমান ডিপ্লয় শেষ হোক)")
        elif status == "unknown":
            report.append(f"unknown: {name} — {rows[-1]['detail']}")
        else:
            report.append(f"in-sync: {name}")

    if apply and missed_now:
        targets_csv = ",".join(_safe_target(n) for n in missed_now)  # taint barrier: argv যাচাই ছাড়া নয়
        cmd = [
            "gh", "workflow", "run", "unified-pipeline.yml",
            "--ref", "main",
            "-f", f"target_service={targets_csv}",
            "-f", "force_deploy=true",
        ]
        runner = gh_runner or (lambda c: subprocess.run(c, check=True, capture_output=True, text=True))
        try:
            runner(cmd)
            report.append(f"redeployed: {', '.join(missed_now)} (force_deploy dispatch)")
        except Exception as exc:  # noqa: BLE001
            _logger.warning("reconcile dispatch error: %s", exc)
            report.append(f"redeploy-failed: {', '.join(missed_now)} — {type(exc).__name__}")
            unknown.extend(missed_now)

    exit_code = 1 if unknown else 0
    return exit_code, rows, "\n".join(report)


def git_log_window_all(head: str) -> list[tuple[str, list[str]]]:
    """no-deploy-yet-এর জন্য: সাম্প্রতিক ইতিহাস (৫০০ কমিট) জুড়ে উইন্ডো।"""
    proc = subprocess.run(
        ["git", "log", "--name-only", "--format=commit:%H", "-n", "500", head],
        check=True,
        capture_output=True,
        text=True,
    )
    return _parse_window(proc.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="লেজার যাচাই (ডিফল্ট আচরণ)")
    parser.add_argument("--apply", action="store_true", help="মিসড সার্ভিস force-deploy dispatch করো")
    parser.add_argument("--advisory", action="store_true", help="ব্যর্থতাও non-fatal (PR lane)")
    parser.add_argument("--targets", default="", help="csv সার্ভিস নাম (ডিফল্ট: সব, ci-runner বাদ)")
    parser.add_argument("--json", action="store_true", help="JSON আউটপুট")
    args = parser.parse_args(argv)

    targets = [t.strip() for t in args.targets.split(",") if t.strip()] or None
    try:
        exit_code, rows, report = reconcile(targets, apply=args.apply)
    except Exception as exc:  # noqa: BLE001 — ফেইল-লাউড, advisory-তে non-fatal
        _logger.warning("reconcile error: %s", exc)
        if args.advisory:
            print(f"advisory: reconcile ব্যর্থ — {type(exc).__name__}")
            return 0
        raise

    if args.json:
        print(json.dumps({"rows": rows, "report": report}, ensure_ascii=False, indent=2))
    else:
        print(report)
    if args.advisory and exit_code:
        print("advisory: অসমতা পাওয়া গেছে (non-fatal)", file=sys.stderr)
        return 0
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
