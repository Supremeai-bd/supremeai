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
    stale-service  Render-এ এই service-ID আর নেই (HTTP 404, retired/stale) —
                   ::warning:: সহ ledger-এ স্পষ্ট রেকর্ড, পুরো reconcile fail নয় (issue #1173-B)
    unknown      লাইভ SHA git-এ নেই (fork/force-push/পুরনো শাখা) — ফেইল-লাউড

`--apply` শুধু **রিডিপ্লয়** করে: একটাই dispatch —
`gh workflow run unified-pipeline.yml --ref main -f target_service=<csv> -f force_deploy=true`
(rollback_service কখনো নয়; ci-runner বাদ; প্রতি ইনভোকেশনে সর্বোচ্চ এক dispatch)।
`--advisory` হলে ব্যর্থতাও non-fatal (PR lane-এর জন্য)।

ব্যবহার:
    python3 ops/ci/reconcile_deploy_ledger.py --check [--targets core,mcp] [--json]
    python3 ops/ci/reconcile_deploy_ledger.py --check --apply
    python3 ops/ci/reconcile_deploy_ledger.py --check --advisory   # PR lane
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import logging
import os
import re
import shutil
import subprocess  # nosec B404 - static list-argv git/gh invocation, shell=False
import sys
from typing import Any

# বাংলা: পরম পথে git/gh (shutil.which) — PATH-হাইজ্যাক ও B607 দুটোই বন্ধ; না মিললে নাম-ফলব্যাক।
_GIT = shutil.which("git") or "git"
_GH = shutil.which("gh") or "gh"

if __package__:
    from .plan_render_deploys import TOPOLOGY_FILES, render_services, resolve_service_id
    from .render_mesh_parity import safe_sha, safe_token
    from .render_trigger_deploy import (
        RenderApiError,
        RenderClient,
        deploy_commit,
        deploy_record,
    )
else:
    from plan_render_deploys import TOPOLOGY_FILES, render_services, resolve_service_id
    from render_mesh_parity import safe_sha, safe_token
    from render_trigger_deploy import (
        RenderApiError,
        RenderClient,
        deploy_commit,
        deploy_record,
    )

# লুপ-গার্ড: এই স্টেটগুলোতে থাকলে নতুন force-deploy নয় — বর্তমান ডিপ্লয় শেষ হওয়ার অপেক্ষা।
# বাংলা (রিভিউ-ফিক্স): Render-এর ``pre_deploy_in_progress``-ও চলমান ডিপ্লয় —
# আগে বাদ পড়ায় pre-deploy মাইগ্রেশন চলাকালীন ভুল "missed" ভারডিক্ট বের হত।
IN_PROGRESS_STATES = {
    "build_in_progress",
    "update_in_progress",
    "pre_deploy_in_progress",
    "queued",
}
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


# বাংলা (CodeQL py/clear-text-logging-sensitive-data — render_mesh_parity নীতি):
# `rows`/`report`-এ **কোনো dynamically-built স্ট্রিং নয়**; মান আসে শুধু এই ধ্রুবক
# টেবিল থেকে (detail_text), safe_token/safe_sha হয়ে, বা literal — অন্যথায়
# taint-চেইন জীবিত থাকে। অচেনা কোড ⇒ "n/a" (fail-closed)।
DETAIL_TEXT = {
    "in-sync": "live release is the expected commit or a descendant",
    "missed": "commits touching watch_paths landed after the live deploy",
    "no-deploy-yet": "no Render deploy record yet",
    "in-progress": "latest deploy still building (loop-guard: skip)",
    "unregistered": "service ID env not configured (UNREGISTERED)",
    "no_api_key": "no Render API key in env",
    "stale_service": "Render service ID not found (HTTP 404) — retired/stale service-ID; ledger marked, reconcile not failed",
    "api_error": "Render API error (see API status for detail)",
    "no_commit": "Render deploy record carries no usable commit",
    "bad_sha": "live commit failed strict hex validation",
    "no_live_deploy": "recent deploys exist but none live (terminal-failed) — manual attention",
    "git_unknown": "live SHA not present in git history (UNKNOWN, not FAIL)",
    "bad_service": "service name not in registry",
    "redeploy_ok": "auto-redeploy triggered",
    "redeploy_failed": "auto-redeploy failed",
}


def detail_text(code: object) -> str:
    if isinstance(code, str):
        for known, text in DETAIL_TEXT.items():
            if code == known:
                return text
    return "n/a"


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
        subprocess.run(  # nosec B603 - static list-argv git read, shell=False
            [_GIT, "cat-file", "-e", f"{live_sha}^{{commit}}"],
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"live SHA {live_sha[:12]} git-এ নেই (unknown)") from exc
    proc = subprocess.run(  # nosec B603 - static list-argv git read, shell=False
        [_GIT, "log", "--name-only", "--format=commit:%H", f"{live_sha}..{head}"],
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


def latest_live_deploy(client: RenderClient, service_id: str, limit: int = 10) -> dict:
    """সর্বশেষ ``live``-স্ট্যাটাস ডিপ্লয় রেকর্ড (রিভিউ-ফিক্স)।

    আগে ``records[0]`` যে-স্ট্যাটাসেই হোক নেওয়া হত — সর্বশেষ deploy
    ``build_failed`` হলে খালি উইন্ডো "in-sync" দেখাত, ঠিক যে missed-deploy কেসটা
    ধরার জন্য ফিচারটি আছে সেটাই মিস হত। এখন রানটাইম রিলিজ = সর্বশেষ live রেকর্ড;
    সাম্প্রতিক কোনোটাই live না থাকলে খালি dict — caller fail-loud "unknown" দেয়।
    """
    records = client.list_deploys(service_id=service_id, limit=limit)
    for record in records:
        parsed = deploy_record(record)
        if parsed.get("status") == "live":
            return parsed
    return {}


def _service_id_for_reconcile(spec: dict) -> str:
    """রেজিস্ট্রি সার্ভিসের Render id — অননুমোদিত/অবৈধ হলে ValueError (রিভিউ-ফিক্স)।

    আগে ``resolve_service_id``-র খালি রিটার্ন RenderClient-এর হার্ডকোডেড
    default primary service-এ ফলব্যাক করত — ভুল সার্ভিসের deploy-হিস্ট্রি থেকে
    ভারডিক্ট! এখন খালি বা ``srv-[a-z0-9]+`` বিন্যাসবহিত id-তেই থামে।
    """
    service_id = resolve_service_id(spec)
    if not service_id or not re.fullmatch(r"srv-[a-z0-9]{8,}", service_id):
        raise ValueError("unregistered or malformed Render service id")
    return service_id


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
    missed_sha_map: dict[str, str] = {}
    unknown: list[str] = []
    report: list[str] = []

    for name in chosen:
        spec = services.get(name)
        if spec is None:
            rows.append({"service": safe_token(name), "status": "unknown", "detail": detail_text("bad_service")})
            unknown.append(name)
            continue
        try:
            # রিভিউ-ফিক্স: খালি/বিন্যাসবহিত id এখন ValueError — RenderClient-এর
            # হার্ডকোডেড default primary-তে নীরব ফলব্যাক বন্ধ (ভুল-সার্ভিস ভারডিক্ট)।
            service_id = _service_id_for_reconcile(spec)
        except Exception as exc:  # noqa: BLE001 — ফেইল-লাউড বার্তা সহ
            _logger.warning("reconcile service-id error: %s", exc)  # বিস্তারিত শুধু লগে
            rows.append({"service": safe_token(name), "status": "unknown", "detail": detail_text("unregistered")})
            unknown.append(name)
            continue
        key_env = spec.get("canonical_api_key_env", "RENDER_API_KEY")
        api_key = os.environ.get(key_env) or os.environ.get("RENDER_API_KEY")
        if not api_key:
            rows.append({"service": safe_token(name), "status": "unknown", "detail": detail_text("no_api_key")})
            unknown.append(name)
            continue
        if key_env not in api_keys:
            api_keys[key_env] = client or RenderClient(api_key)
        render = api_keys[key_env]
        try:
            current = latest_deploy(render, service_id)
        except RenderApiError as exc:
            if exc.status == 404:
                # বাংলা (#1173-B): HTTP 404 = Render-এ এই service-ID নেই (retired/stale)।
                # পুরো ledger fail নয়: ::warning:: দৃশ্যমান + rows/report-এ 'stale-service'
                # রেকর্ড (ড্রিফ্ট লুকানো যাবে না — stale স্পষ্ট থাকবে); আসল API ব্যর্থতা
                # (404 ছাড়া অন্য 4xx/5xx) এখনো আগের মতোই fail করবে। stale সার্ভিসে
                # redeploy dispatch অর্থহীন — missed-তালিকায়ও যাবে না।
                print(
                    f"::warning:: reconcile: {safe_token(name)} ({safe_token(service_id)}): HTTP 404 — stale/retired Render service-ID; ledger marked 'stale-service', reconcile not failed",
                    file=sys.stderr,
                )
                rows.append(
                    {
                        "service": safe_token(name),
                        "status": "stale-service",
                        "service_id": safe_token(service_id),
                        "detail": detail_text("stale_service"),
                    }
                )
                report.append(
                    f"stale-service: {safe_token(name)} ({safe_token(service_id)}) — HTTP 404; update service-ID or mark decommissioned (owner action)"
                )
                continue
            _logger.warning("reconcile api error: %s", exc)  # বিস্তারিত শুধু লগে (clear-text ব্যারিয়ার)
            rows.append({"service": safe_token(name), "status": "unknown", "detail": detail_text("api_error")})
            unknown.append(name)
            continue
        window: list[tuple[str, list[str]]] = []
        if not current:
            # কোনো ডিপ্লয় রেকর্ডই নেই → no-deploy-yet (৫০০-কমিট উইন্ডো)।
            live_sha = ""
            window = git_log_window_all(head)
            status, touching = decide_service(spec, {}, window)
        elif current.get("status") in IN_PROGRESS_STATES:
            # লুপ-গার্ড: চলমান ডিপ্লয় — live খোঁজার দরকার নেই, স্কিপ।
            live_sha = deploy_commit(current) or ""
            status, touching = "in-progress", []
        else:
            # রিভিউ-ফিক্স: রানটাইম রিলিজ = সর্বশেষ ``live`` রেকর্ড — records[0] নয়।
            live = latest_live_deploy(render, service_id)
            if not live:
                # রেকর্ড আছে কিন্তু সাম্প্রতিক কোনোটাই live নয় (সব failed/canceled) —
                # ভুল "in-sync" নয়, আর অন্ধ force-redeploy-ও নয়: fail-loud।
                rows.append({"service": safe_token(name), "status": "unknown", "detail": detail_text("no_live_deploy")})
                unknown.append(name)
                continue
            live_sha = deploy_commit(live) or ""
            if not live_sha:
                # রিভিউ-ফিক্স: live রেকর্ডে commit নেই → আগে ৫০০-কমিট উইন্ডোতে
                # পুরনো touching কমিট পেয়ে বারবার ভুল "missed" force-redeploy হত।
                rows.append({"service": safe_token(name), "status": "unknown", "detail": detail_text("no_commit")})
                unknown.append(name)
                continue
            if not _SHA_RE.fullmatch(live_sha):
                # রিভিউ-ফিক্স: bad_sha স্টেট এখন সত্যিই অপ্রাপ্য নয় (আগে অর্থহীন
                # `safe_sha(...) == "—"` শর্ত ছিল)।
                rows.append({"service": safe_token(name), "status": "unknown", "detail": detail_text("bad_sha")})
                unknown.append(name)
                continue
            try:
                window = git_log_window(live_sha, head)
            except ValueError as exc:
                _logger.warning("reconcile git window error: %s", exc)
                rows.append({"service": safe_token(name), "status": "unknown", "detail": detail_text("git_unknown")})
                unknown.append(name)
                continue
            status, touching = decide_service(spec, live, window)
        rows.append(
            {
                "service": safe_token(name),
                "status": status,
                "live_sha": safe_sha(live_sha) if live_sha else "-",
                "missed_at": [safe_sha(sha) for sha in touching],
                "detail": detail_text(status if status != "missed" else "missed"),
            }
        )
        if status == "missed":
            missed_now.append(name)
            missed_sha_map[name] = safe_sha(touching[-1])
            report.append(f"missed: {safe_token(name)} (missed at {safe_sha(touching[-1])})")
        elif status == "no-deploy-yet":
            missed_now.append(name)
            missed_sha_map[name] = "-"
            report.append(f"missed: {safe_token(name)} ({detail_text('no-deploy-yet')})")
        elif status == "in-progress":
            report.append(f"in-progress: {safe_token(name)} ({detail_text('in-progress')})")
        else:
            report.append(f"in-sync: {safe_token(name)}")

    if apply and missed_now:
        targets_csv = ",".join(_safe_target(n) for n in missed_now)  # taint barrier: argv যাচাই ছাড়া নয়
        cmd = [
            _GH, "workflow", "run", "unified-pipeline.yml",
            "--ref", "main",
            "-f", f"target_service={targets_csv}",
            "-f", "force_deploy=true",
        ]
        runner = gh_runner or (
            lambda c: subprocess.run(c, check=True, capture_output=True, text=True)  # nosec B603 - static gh argv, shell=False
        )
        try:
            runner(cmd)
            for n in missed_now:  # গ্রহণযোগ্যতা-বার্তা: "redeployed: svc (missed at <sha>)"
                report.append(f"redeployed: {safe_token(n)} (missed at {missed_sha_map.get(n, '-')})")
        except Exception as exc:  # noqa: BLE001
            _logger.warning("reconcile dispatch error: %s", exc)
            report.append(f"redeploy-failed: {', '.join(safe_token(n) for n in missed_now)} ({detail_text('redeploy_failed')})")
            unknown.extend(missed_now)

    exit_code = 1 if unknown else 0
    return exit_code, rows, "\n".join(report)


def git_log_window_all(head: str) -> list[tuple[str, list[str]]]:
    """no-deploy-yet-এর জন্য: সাম্প্রতিক ইতিহাস (৫০০ কমিট) জুড়ে উইন্ডো।"""
    proc = subprocess.run(  # nosec B603 - static list-argv git read, shell=False
        [_GIT, "log", "--name-only", "--format=commit:%H", "-n", "500", head],
        check=True,
        capture_output=True,
        text=True,
    )
    return _parse_window(proc.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="(compat no-op) লেজার যাচাই ডিফল্ট আচরণ — সবসময় চলে; apply ছাড়া check-only",
    )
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
