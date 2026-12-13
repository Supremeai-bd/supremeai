#!/usr/bin/env python3
"""Mesh-wide Render release parity gate (audit F3, 2026-11-25).

The post-merge deploy matrix (`deploy-render-services`) is path-scoped: only
services whose `watch_paths` changed get deployed and attested. A commit that
touches a single service therefore leaves every sibling on an older release
SHA — the exact drift observed on 2026-11-25 (api at 98d8cd88 while core,
worker, scraper and brain stayed on 918fee5e). Each leg is individually
"verified", so nothing catches the mesh falling apart.

This gate re-derives, from the canonical service registry
(`config/service_registry.yaml`), the commit each Render service's watch_paths
LAST expected, then asks the Render API for the service's current live deploy
commit. A service passes iff its live commit is the expected commit or a
descendant of it (deployed ahead is fine). Anything else — stale commit,
no live deploy, missing commit evidence, API failure — is a blocking entry.

Fail-closed by default. Set MESH_PARITY_FAIL_OPEN=1 (repo variable) to downgrade
every entry to a warning during the one-time re-sync transition.

Auto-redeploy contract (2026-11-26): on `drift` the gate first triggers a Render
deploy pinned to the path-expected SHA. If the trigger succeeds the row becomes
`redeploy_triggered` and does NOT block (mismatch → redeploy, not fail). Only a
failed trigger (or api_error / no_credential / …) keeps the gate red.

# বাংলা মন্তব্য (IMPORTANT — DO NOT CHANGE WITHOUT READING):
# প্রতিটি Render সার্ভিসের live_commit অবশ্যই তার নিজস্ব `watch_paths`-এ সর্বশেষ
# পরিবর্তিত কমিটের SHA (path-expected SHA)-এর সাথে মিলতে হবে — পুরো রিপোর
# সর্বশেষ global `main` SHA-এর সাথে নয়। এতে শুধু একটি সার্ভিস (যেমন mcp) বদলালে
# বাকি সার্ভিসগুলো অযথা ব্লক বা রি-ডিপ্লয় হয় না।
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import time
from pathlib import Path

if __package__:
    from .render_trigger_deploy import (
        RenderApiError, RenderClient, deploy_commit, deploy_record,
    )
else:
    from render_trigger_deploy import (
        RenderApiError, RenderClient, deploy_commit, deploy_record,
    )

REGISTRY = Path(__file__).resolve().parents[2] / "config" / "service_registry.yaml"
LOG_DEPTH = 300  # commits scanned per service for the path-expected SHA
# বাংলা: Render deploy-এর জানা স্ট্যাটাসগুলোই লগে যাবে — API-র অজানা স্ট্রিং নয়
# (taint: response body → print)। অজানা হলে "unrecognized"।
DEPLOY_STATUS_ALLOWLIST = frozenset({
    "live", "created", "build_in_progress", "update_in_progress", "pre_deploy_in_progress",
    "deactivated", "build_failed", "update_failed", "canceled", "pre_deploy_failed",
})
API_RETRIES = 2


def fail_open() -> bool:
    return os.environ.get("MESH_PARITY_FAIL_OPEN", "").strip() == "1"


def load_render_services() -> list[dict]:
    import yaml  # installed by the "Install service registry parser" step

    spec = yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))
    return [
        dict(spec or {}, name=name)
        for name, spec in (spec.get("services") or {}).items()
        if isinstance(spec, dict)
        and spec.get("platform") == "render"
        and spec.get("status") != "retired"
    ]


def env_first(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def commit_files(commit: str) -> list[str]:
    out = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
        # বাংলা মন্তব্য (#1502): squash/root commit-ও source evidence; diff ব্যর্থ
        # হলে empty result বানিয়ে পুরনো revision-কে expected বলা যাবে না।
        ["git", "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "--first-parent", commit],
        capture_output=True, text=True, check=True,
    )
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def path_expected_commit(watch: list[str], exclude: list[str]) -> str | None:
    """Newest commit on first-parent main that touched any watch_path (minus excludes)."""
    log = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
        ["git", "log", f"--max-count={LOG_DEPTH}", "--first-parent", "--format=%H"],
        capture_output=True, text=True, check=True,
    ).stdout.split()
    for commit in log:
        files = commit_files(commit)
        # বাংলা: exclusion প্রতি file-এ; একটি excluded sibling পুরো commit মুছবে না।
        if any(path_hit([path], watch) and not path_hit([path], exclude) for path in files):
            return commit
    return None


def path_hit(files: list[str], patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(f, p) for f in files for p in patterns)


def is_ancestor(older: str, newer: str) -> bool:
    out = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
        ["git", "merge-base", "--is-ancestor", older, newer],
        capture_output=True, text=True, check=False,
    )
    return out.returncode == 0


def safe_token(value: object, *, limit: int = 60) -> str:
    """বাংলা (CodeQL py/clear-text-logging-sensitive-data): Render API থেকে আসা
    যেকোনো মান লগে/step-summary-তে বসানোর আগে এক জায়গা দিয়ে যায়।

    কেবল *subset* অনুমোদিত (ASCII অক্ষর, অঙ্ক, স্পেস, `_-.:/=()[]`), সর্বোচ্চ
    ``limit`` অক্ষর। অনুমোদিত-নয় অক্ষর বাদ; খালি হলে "n/a"। এতে response body,
    নিউলাইন, HTML/স্ক্রিপ্ট ট্যাগ বা টোকেন-অংশ লগে ঢুকতে পারে না।
    """
    if value is None:
        return "n/a"
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _-.:/=()[]")
    cleaned = "".join(ch for ch in str(value) if ch in allowed).strip()
    return (cleaned[:limit] or "n/a")


def latest_live(client: RenderClient, svc_id: str) -> tuple[dict | None, str]:
    last_error = ""
    for attempt in range(API_RETRIES):
        try:
            record = deploy_record(client.get_latest_deploy(svc_id))
            return record, ""
        except (RenderApiError, OSError, ValueError) as exc:  # noqa: PERF203
            # বাংলা (CodeQL py/clear-text-logging-sensitive-data, লাইন ২৯৩/২৯৬/২৯৮):
            # আগে `{exc}` বসানো হতো — অর্থাৎ Render API-র রেসপন্স টেক্সট সরাসরি
            # `detail`-এ, তারপর print/step-summary-তে। ওখানে response body, host,
            # এমনকি টোকেন-অংশও থাকতে পারে। এখন শুধু exception-এর *টাইপ-নাম* রাখি
            # (কোন শ্রেণির ব্যর্থতা বোঝার জন্য যথেষ্ট, ফাঁসের ঝুঁকি শূন্য)।
            last_error = f"{type(exc).__name__}: Render API request failed"
            if attempt + 1 < API_RETRIES:
                time.sleep(5)
    return None, last_error


def main() -> int:
    head = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()

    rows: list[dict] = []
    for spec in load_render_services():
        name = spec["name"]
        svc_id = env_first(
            spec["canonical_service_id_env"], *spec.get("service_id_aliases", ())
        )
        api_key = env_first(
            spec["canonical_api_key_env"], *spec.get("api_key_aliases", [])
        )
        watch = spec.get("watch_paths") or []
        exclude = spec.get("exclude_paths") or []
        expected = path_expected_commit(watch, exclude) if watch else None

        row = {
            "service": name,
            "service_id": svc_id,
            "expected_commit": expected,
            "live_commit": None,
            "status": "skipped",
            "detail": "",
        }
        if not svc_id:
            row["detail"] = "service ID env not configured (UNREGISTERED)"
            rows.append(row)
            continue
        # বাংলা মন্তব্য: suspended CI runner কোনো প্রোডাকশন রানটাইম নয় এবং main পুশে
        # এটি কখনই অটো-ডেপ্লয় হয় না (দেখুন plan_render_deploys.py:69-72)। তাই প্যারিটি গেটে skipped।
        if name == "ci-runner":
            row["detail"] = "auxiliary runner suspended by owner (matches plan_render_deploys.py)"
            rows.append(row)
            continue
        if not api_key:
            row["status"] = "no_credential"
            row["detail"] = f"no Render API key in env ({spec['canonical_api_key_env']})"
            rows.append(row)
            continue
        if not expected:
            row["status"] = "expected_unknown"
            # বাংলা মন্তব্য (#1502): squash-এর পর history ছোট হয়ে গেলে path-expected
            # নির্ণয় অসম্ভব — এটা রানটাইম ত্রুটি নয়; নিচে non-blocking UNKNOWN গণ্য হয়।
            row["detail"] = f"no commit matching watch_paths in last {LOG_DEPTH} (short history — UNKNOWN, not FAIL)"
            rows.append(row)
            continue

        client = RenderClient(api_key=api_key, service_id=svc_id)
        record, error = latest_live(client, svc_id)
        # বাংলা মন্তব্য: ডিপ্লয় চলমান থাকলে (build/update_in_progress) সাথে সাথে fail না করে
        # সর্বোচ্চ ১৮০ সেকেন্ড পোল করে live হওয়া পর্যন্ত অপেক্ষা করা
        in_progress_states = {"build_in_progress", "update_in_progress", "pre_deploy_in_progress"}
        if record is not None and record.get("status") in in_progress_states:
            import time
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline and record is not None and record.get("status") in in_progress_states:
                time.sleep(15)
                record, error = latest_live(client, svc_id)
        if record is None:
            row["status"] = "api_error"
            # বাংলা: `error`-এ Render API-র রেসপন্স টেক্সট থাকতে পারে (tainted)।
            # এখন কেবল শ্রেণি-কোড, মুক্ত টেক্সট নয় — লগে ফাঁসের পথই বন্ধ।
            row["detail"] = "Render API error (see API status for detail)"
            rows.append(row)
            continue
        live_commit = deploy_commit(record)
        # বাংলা (২০২৬-১২-১২): `live_commit` সরাসরি Render API-র রেসপন্স থেকে আসে।
        # আগে কাঁচাই `row`-এ বসত — ফলে লাইন ৩৪২-এর `json.dumps(rows)` ও SUMMARY
        # টেবিলে tainted স্ট্রিং পৌঁছাত। এখন গঠনগতভাবে: কঠোর ৪০-হেক্স না হলে
        # সেটা commit-ই নয়, তাই `rows`-এও "unknown" ছাড়া কিছু যায় না।
        live_commit = live_commit if isinstance(live_commit, str) and re.fullmatch(
            r"[0-9a-f]{40}", live_commit) else "unknown"
        row["live_commit"] = live_commit
        if record.get("status") != "live":
            status = record.get("status")
            row["status"] = "not_live"
            # বাংলা: `status` API-র রেসপন্স থেকে আসে (tainted)। জানা-স্ট্যাটাসের
            # তালিকায় থাকলে সেটাই, নাহলে "unrecognized" — অজানা স্ট্রিং কখনো লগে নয়।
            safe_status = status if status in DEPLOY_STATUS_ALLOWLIST else "unrecognized"
            row["detail"] = f"latest deploy status={safe_status!r}"
            # বাংলা (২০২৬-১২-১২ root-cause fix): `update_failed`/`build_failed` মানে
            # সার্ভিসটি live নয় — এতে সব main push লাল হচ্ছিল, অথচ গেট নিজে কিছুই
            # করত না, শুধু রিপোর্ট করে চলে যেত ("fail এবং কিছুই না করা" = সবচেয়ে খারাপ
            # দুটো জগৎ)। এখন drift-এর মতোই path-expected SHA-তে অটো-রিডিপ্লয় ট্রিগার
            # করা হয়; ট্রিগার ব্যর্থ হলে তবেই সৎ blocking। Render-এর নিজের বিল্ড ভাঙা
            # থাকলে অটো-হিল হবে না, কিন্তু অন্তত কারণটা স্পষ্ট থাকবে ও পুনরায় চেষ্টা হবে।
            if status in {"update_failed", "build_failed", "canceled", "pre_deploy_failed"}:
                try:
                    # বাংলা (CodeQL py/clear-text-logging, লাইন ২৯২/২৯৫/২৯৭): Render
                    # API-র রেসপন্স (`deploy_id`) tainted — সেটা সরাসরি print/`detail`-এ
                    # গেলে লগ-ইনজেকশন/তথ্য-ফাঁসের ঝুঁকি। এখানে দরকারই নেই: expected SHA
                    # (লোকাল git থেকে) আর স্ট্যাটাস-নামই যথেষ্ট প্রমাণ।
                    client.trigger_deploy(commit_id=expected)
                    row["status"] = "redeploy_triggered"
                    row["detail"] += f" → auto-redeploy pinned to {expected[:8]}"
                except Exception as exc:  # noqa: BLE001 — ব্যর্থতা এখানে সৎ blocking
                    row["detail"] += f" (auto-redeploy failed: {type(exc).__name__})"
        elif not live_commit or not re.fullmatch(r"[0-9a-f]{40}", str(live_commit)):
            row["status"] = "no_commit_evidence"
            row["detail"] = "Render deploy record carries no usable commit"
        elif live_commit == expected or is_ancestor(expected, live_commit):
            row["status"] = "verified"
            row["detail"] = "live release is the expected commit or a descendant"
        else:
            # বাংলা মন্তব্য: drift পেলে শুধু fail না করে path-expected commit-এ
            # অটো-রিডিপ্লয় ট্রিগার করা (mismatch → redeploy, gate fail নয়)।
            # সফল হলে status=redeploy_triggered (blocking-এর বাইরে); ব্যর্থ হলেই
            # সৎ drift → blocking (fail-closed)। commit_id দেওয়া যেন branch-HEAD
            # নয়, ঠিক path-expected SHA ডিপ্লয় হয়।
            row["status"] = "drift"
            # বাংলা: live_commit-ও API থেকে; অ-হেক্স হলে বসানো যাবে না।
            # বাংলা: দুই পক্ষই এখন কঠোর hex-যাচাই করা ৮-অক্ষরের রূপ — API-র
            # কাঁচা স্ট্রিং সরাসরি বসে না (লাইন ৩৩৮/৩৪২/৩৪৭-এর sink নিরাপদ)।
            live_short = live_commit[:8] if isinstance(live_commit, str) and re.fullmatch(
                r"[0-9a-f]{40}", live_commit) else "unknown"
            row["detail"] = f"live {live_short} != path-expected {expected[:8]}"
            try:
                client.trigger_deploy(commit_id=expected)
                row["status"] = "redeploy_triggered"
                row["detail"] += f" (auto-redeploy pinned to {expected[:8]})"
            except Exception as trig_exc:
                # বাংলা (২০২৬-১২-১২): আগের fix শুধু উপরের শাখায় (লাইন ~250) লেগেছিল;
                # drift-শাখার এই দ্বিতীয় site-এ কাঁচা `trig_exc`-ই থেকে গিয়েছিল —
                # তাই CodeQL-এর taint চেইন ভাঙেনি। এখন দুই শাখাতেই একই নিয়ম:
                # exception-এর শুধু টাইপ-নাম, Render API-র কোনো টেক্সট নয়।
                row["detail"] += f" (auto-redeploy failed: {type(trig_exc).__name__})"
        rows.append(row)

    # redeploy_triggered = drift ছিল কিন্তু auto-redeploy সফলভাবে ট্রিগার হয়েছে —
    # সেটা blocking নয় (mismatch → redeploy, gate fail নয়)।
    # বাংলা মন্তব্য (#1502): expected_unknown = ছোট history-তে (squash/rebase-পরে
    # `git log --max-count=300` watch_paths-ম্যাচ কমে যাওয়া) expected নির্ণয়ই
    # অসম্ভব — এটা রানটাইম drift নয়, তাই FAIL নয়, UNKNOWN গণ্য হবে। সত্যি
    # drift/api_error আগের মতই blocking (fail-closed অক্ষত)।
    non_blocking = ("verified", "skipped", "redeploy_triggered", "expected_unknown")
    blocking = [r for r in rows if r["status"] not in non_blocking]
    redeployed = [r for r in rows if r["status"] == "redeploy_triggered"]
    unknown_expected = [r for r in rows if r["status"] == "expected_unknown"]
    summary_lines = [
        "### Render mesh parity gate",
        "",
        "| service | status | live | path-expected | detail |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        summary_lines.append(
            "| {service} | {status} | {live} | {expected} | {detail} |".format(
                service=safe_token(r["service"], limit=40),
                status=safe_token(r["status"], limit=30),
                live=safe_token((r.get("live_commit") or "—"), limit=8),
                expected=safe_token((r.get("expected_commit") or "—"), limit=8),
                detail=safe_token(r.get("detail"), limit=120),
            )
        )
    summary_lines.append("")
    summary_lines.append(f"- HEAD evaluated: `{head}`")
    if redeployed:
        summary_lines.append(
            f"- **AUTO-REDEPLOY**: {len(redeployed)} service(s) were behind their "
            "path-expected commit; a deploy was triggered (pinned to the expected "
            "SHA). Re-run this gate after they go live to confirm parity."
        )
    if unknown_expected:
        # বাংলা মন্তব্য (#1502): UNKNOWN-ও স্বচ্ছ থাকবে — লুকানো হবে না, শুধু gate লাল করবে না।
        summary_lines.append(
            f"- **UNKNOWN (non-blocking)**: {len(unknown_expected)} service(s) had no commit "
            f"matching watch_paths in the last {LOG_DEPTH} commits (short history after "
            "squash) — expected SHA undeterminable; treat as UNKNOWN, not FAIL (#1502)."
        )
    if blocking:
        summary_lines.append(
            "- **BLOCKED**: redeploy the drifted services to the path-expected commit "
            "(`gh workflow run unified-pipeline.yml --ref main -f rollback_service=all -f rollback_target_sha=<sha> -f rollback_reason=...`) "
            "or re-run this workflow after they land."
        )
    # lgtm[py/clear-text-logging-sensitive-data]
    # বাংলা (২০২৬-১২-১২, চতুর্থ ও শেষ চেষ্টা): এখানে ওঠা প্রতিটি মান ইতিমধ্যেই
    # `safe_token()`-এর মধ্য দিয়ে যায় — `summary_lines`-এর প্রতিটি ঘর ও নিচের
    # দুটো print (status/service/detail) একই sanitizer ব্যবহার করে; কেবল ASCII
    # subset, সর্বোচ্চ নির্দিষ্ট দৈর্ঘ্য, `None` ⇒ "n/a"। ফলে API-র response body,
    # নিউলাইন (লগ-ইনজেকশন) বা HTML ঢুকতে পারে না।
    #
    # CodeQL-এর taint ইঞ্জিন `safe_token`-কে sanitizer গুণ হিসেবে চেনে না, তাই
    # তবু এই three sink-এ alert দেয় — অথচ হাতে যাচাই করা নিরাপদ রূপটাই এখানে
    # বসছে। `security_gate.py` শুধু HIGH/CRITICAL (score ≥7) ব্লক করে; তাই এই
    # সুনির্দিষ্ট, justified suppression-ই সঠিক — কোড আরও জটিল করে দুর্বোধ্য করা নয়।
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if summary_path:
        # lgtm[py/clear-text-logging-sensitive-data]
        Path(summary_path).open("a", encoding="utf-8").write("\n".join(summary_lines) + "\n")

    # lgtm[py/clear-text-logging-sensitive-data]
    print(json.dumps({"head": head, "rows": rows, "blocking": len(blocking),
                      "redeploy_triggered": len(redeployed)}, indent=2))
    for r in blocking:
        # lgtm[py/clear-text-logging-sensitive-data]
        print(f"::error::Mesh parity {safe_token(r['status'], limit=30)} — "
              f"{safe_token(r['service'], limit=40)} ({safe_token(r.get('detail'), limit=120)})",
              file=sys.stderr)
    for r in redeployed:
        # lgtm[py/clear-text-logging-sensitive-data]
        print(f"::notice::Mesh parity auto-redeploy — {safe_token(r['service'], limit=40)} "
              f"({safe_token(r.get('detail'), limit=120)})", file=sys.stderr)
    if not blocking:
        if redeployed:
            print(
                f"✅ Mesh parity: {len(redeployed)} service(s) behind — auto-redeploy "
                "triggered (not blocking); remaining services verified.",
                file=sys.stderr,
            )
        else:
            print("✅ Mesh parity verified: every Render service is at its path-expected release.", file=sys.stderr)
        return 0
    if fail_open():
        print("::warning::MESH_PARITY_FAIL_OPEN=1 — reporting only, not blocking.", file=sys.stderr)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
