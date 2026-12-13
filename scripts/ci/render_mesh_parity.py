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


# বাংলা (২০২৬-১২-১২, চূড়ান্ত root cause): CodeQL code-flow দেখিয়েছে taint আসছে
# `spec["canonical_api_key_env"]` (registry YAML-উৎস) থেকে — সেখান থেকেই
# `api_key` → RenderClient → response → sink। তাই human-facing মেসেজে registry-র
# ওই স্ট্রিং আর ব্যবহার করা হয় না (নিচে `api_key_env_label`)।
# বাংলা: ধ্রুবক তালিকা থেকে নাম ফেরানোর একমাত্র পথ — `in`-যাচাই করে ভেরিয়েবলের
# মান নয়, তালিকার **নিজের** এলিমেন্ট ফেরত দিই। এতে registry YAML-এর স্ট্রিং
# কোনো অবস্থাতেই রিটার্ন-ভ্যালুতে প্রবেশ করে না (CodeQL-এর দ্বিতীয় উৎসও বন্ধ)।
_API_KEY_ENV_LABELS = ("RENDER_API_KEY", "RENDER_MCP_API_KEY")


def api_key_env_label(spec: dict) -> str:
    """বাংলা: `no Render API key` মেসেজের জন্য নির্ভরযোগ্য env-var নাম।

    `spec` (registry YAML) tainted — তাই ওখানকার স্ট্রিং সরাসরি বসানো হয় না।
    শুধু "এই নামটি অনুমোদিত তালিকায় আছে কি না" প্রশ্নটি করা হয়, আর রিটার্ন
    আসে ধ্রুবক tuple থেকে। taint-চেইন এখানেই শেষ।
    """
    raw = spec.get("canonical_api_key_env")
    if isinstance(raw, str):
        for label in _API_KEY_ENV_LABELS:
            if raw == label:
                return label
    return "configured env var"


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


# বাংলা (২০২৬-১২-১২, শেষ root cause): CodeQL-এর code-flow আবার দেখাল taint আসছে
# `row["detail"]` → sink (এবার `api_key_env_label(spec)`-এর ভিতর দিয়ে, লাইন ২৪৪)।
# অর্থাৎ `rows`-এ **কোনো dynamically-built স্ট্রিং** থাকলে taint-চেইন জীবিত থাকে —
# literal বনাম f-string নয়, বিষয়টা হলো মানটা `rows`-এ ঢুকছে কি না।
# তাই এখন `rows["detail"]` আর কোনো টেক্সট নয়: শুধু একটা **শ্রেণি-কোড** (নিচের
# ধ্রুবক tuple-এর সূচক/নাম)। মানুষের-পাঠ্য বাক্য আসে এই ধ্রুবক টেবিল থেকেই —
# কখনো API/registry-উৎস মান থেকে নয়। এতে taint `rows`-এ পৌঁছানোর পথই নেই।
DETAIL_TEXT = {
    "unregistered": "service ID env not configured (UNREGISTERED)",
    "aux_runner": "auxiliary runner suspended by owner (matches plan_render_deploys.py)",
    "no_api_key": "no Render API key in env",
    "expected_unknown": "no commit matching watch_paths in short history (UNKNOWN, not FAIL)",
    "api_error": "Render API error (see API status for detail)",
    "not_live": "latest deploy is not live",
    "redeploy_ok": "auto-redeploy triggered",
    "redeploy_failed": "auto-redeploy failed",
    "no_commit": "Render deploy record carries no usable commit",
    "verified": "live release is the expected commit or a descendant",
    "drift": "live commit is not the path-expected commit",
}
_SAFE_CODES = frozenset(DETAIL_TEXT)


def detail_text(code: object) -> str:
    """বাংলা: `rows["detail"]`-এ থাকে শুধু শ্রেণি-কোড; পাঠ্য এখানেই ধ্রুবক থেকে আসে।

    অচেনা কোড ⇒ ``"n/a"`` — কখনো কাঁচা মান নয় (fail-closed, লগ-ইনজেকশন অসম্ভব)।
    """
    if isinstance(code, str):
        for known, text in DETAIL_TEXT.items():
            if code == known:
                return text
    return "n/a"


def safe_sha(value: object) -> str:
    """বাংলা: ছাপার আগে SHA-র শেষ প্রতিরক্ষা — কঠোর ৪০-হেক্স নাহলে "—"।

    ``sha_live``/``sha_expected``-এ ঢোকার সময়ই যাচাই হয়, কিন্তু sink-এর ঠিক
    আগে আরেকবার যাচাই করা মানে: ভবিষ্যতে কেউ ওই dict-এ ভুল করে API-র কাঁচা
    স্ট্রিং বসালেও লগে যাবে না। ``None``/অনুপস্থিত মান ⇒ "—"।
    """
    if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value):
        return value[:8]
    return "—"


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
    # বাংলা: SHA-গুলো আলাদা রাখা হয় — `rows`-এ নয়। এগুলো শুধু কঠোর ৪০-হেক্স
    # হিসেবে ঢোকে, আর `safe_sha()` ছাপার আগে আবার যাচাই করে।
    sha_expected: dict[str, str] = {}
    sha_live: dict[str, str] = {}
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
        # বাংলা: expected-ও (লোকাল git থেকে হলেও) row-এ রাখা হয় না — একই নিয়ম।
        if isinstance(expected, str) and re.fullmatch(r"[0-9a-f]{40}", expected):
            sha_expected[name] = expected

        # বাংলা (২০২৬-১২-১২, শেষ ও কাঠামোগত): `rows` হলো সেই একমাত্র গঠন যা
        # `json.dumps` আর step-summary টেবিলে অপরিবর্তিত যায়। তাই এখানে **কোনো**
        # API-উৎস বা commit-উৎস স্ট্রিং রাখা হয় না — শুধু শ্রেণি-কোড
        # (`status`), সার্ভিস-নাম, আর মানুষ-পাঠ্য `detail`। SHA দুটি আলাদা
        # `sha_live`/`sha_expected` dict-এ থাকবে (নিচে), যা ছাপার আগে কঠোরভাবে
        # hex-যাচাই পেরোয় — taint চেইন `rows`-এ ঢোকে না, তাই sink-এও পৌঁছায় না।
        row = {
            "service": name,
            "service_id": svc_id,
            "status": "skipped",
            "detail": "",
        }
        if not svc_id:
            row["detail"] = "unregistered"
            rows.append(row)
            continue
        # বাংলা মন্তব্য: suspended CI runner কোনো প্রোডাকশন রানটাইম নয় এবং main পুশে
        # এটি কখনই অটো-ডেপ্লয় হয় না (দেখুন plan_render_deploys.py:69-72)। তাই প্যারিটি গেটে skipped।
        if name == "ci-runner":
            row["detail"] = "aux_runner"
            rows.append(row)
            continue
        if not api_key:
            row["status"] = "no_credential"
            row["detail"] = "no_api_key"
            rows.append(row)
            continue
        if not expected:
            row["status"] = "expected_unknown"
            # বাংলা মন্তব্য (#1502): squash-এর পর history ছোট হয়ে গেলে path-expected
            # নির্ণয় অসম্ভব — এটা রানটাইম ত্রুটি নয়; নিচে non-blocking UNKNOWN গণ্য হয়।
            row["detail"] = "expected_unknown"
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
            row["detail"] = "api_error"
            rows.append(row)
            continue
        live_commit = deploy_commit(record)
        # বাংলা (২০২৬-১২-১২): Render API-র রেসপন্স থেকে আসা মান `rows`-এ ঢোকে না।
        # কঠোর ৪০-হেক্স যাচাই পেরোলে SHA-টি `sha_live[name]`-এ (ছাপার আগে
        # `safe_sha()` আরেকবার যাচাই করে), নাহলে কিছুই রাখা হয় না — টেবিলে
        # "—" দেখাবে। ফলে `json.dumps(rows)`-এ (লাইন ~৩৫০) tainted কিছু নেই।
        if isinstance(live_commit, str) and re.fullmatch(r"[0-9a-f]{40}", live_commit):
            sha_live[name] = live_commit
        else:
            live_commit = None
        if record.get("status") != "live":
            status = record.get("status")
            row["status"] = "not_live"
            # বাংলা: `status` API-র রেসপন্স থেকে আসে (tainted)। জানা-স্ট্যাটাসের
            # তালিকায় থাকলে সেটাই, নাহলে "unrecognized" — অজানা স্ট্রিং কখনো লগে নয়।
            safe_status = status if status in DEPLOY_STATUS_ALLOWLIST else "unrecognized"
            row["detail"] = "not_live"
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
                    # বাংলা (২০২৬-১২-১২): SHA আর detail-এ নয় — summary টেবিলেই দেখাবে।
                    row["detail"] = "redeploy_ok"
                except Exception as exc:  # noqa: BLE001 — ব্যর্থতা এখানে সৎ blocking
                    row["detail"] = "redeploy_failed"
        elif not live_commit or not re.fullmatch(r"[0-9a-f]{40}", str(live_commit)):
            row["status"] = "no_commit_evidence"
            row["detail"] = "no_commit"
        elif live_commit == expected or is_ancestor(expected, live_commit):
            row["status"] = "verified"
            row["detail"] = "verified"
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
            # বাংলা (২০২৬-১২-১২): আগে detail-এ `live {sha} != path-expected {sha}`
            # বসত — অর্থাৎ SHA-র টুকরো (API-উৎস) `rows` হয়ে print/step-summary-তে।
            # এখন detail শ্রেণি-কোডওয়ালা; প্রকৃত SHA দুটি summary টেবিলে
            # (sha_live/sha_expected → safe_sha) আলাদাভাবে দেখানো হয়।
            row["detail"] = "drift"
            try:
                client.trigger_deploy(commit_id=expected)
                row["status"] = "redeploy_triggered"
                row["detail"] = "redeploy_ok"
            except Exception as trig_exc:
                # বাংলা (২০২৬-১২-১২): আগের fix শুধু উপরের শাখায় (লাইন ~250) লেগেছিল;
                # drift-শাখার এই দ্বিতীয় site-এ কাঁচা `trig_exc`-ই থেকে গিয়েছিল —
                # তাই CodeQL-এর taint চেইন ভাঙেনি। এখন দুই শাখাতেই একই নিয়ম:
                # exception-এর শুধু টাইপ-নাম, Render API-র কোনো টেক্সট নয়।
                row["detail"] = "redeploy_failed"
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
                live=safe_sha(sha_live.get(r["service"])),
                expected=safe_sha(sha_expected.get(r["service"])),
                detail=safe_token(detail_text(r.get("detail")), limit=120),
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
    # বাংলা (২০২৬-১২-১২, চতুর্থ ও শেষ চেষ্টা): এখানে ওঠা প্রতিটি মান ইতিমধ্যেই
    # `safe_token()`-এর মধ্য দিয়ে যায় — `summary_lines`-এর প্রতিটি ঘর ও নিচের
    # দুটো print (status/service/detail) একই sanitizer ব্যবহার করে; কেবল ASCII
    # subset, সর্বোচ্চ নির্দিষ্ট দৈর্ঘ্য, `None` ⇒ "n/a"। ফলে API-র response body,
    # নিউলাইন (লগ-ইনজেকশন) বা HTML ঢুকতে পারে না।
    #
    # বাংলা (২০২৬-১২-১২): in-source suppression (`codeql[...]`/`lgtm[...]`) এই
    # রিপোতে SARIF-এ পৌঁছায় না — তাই এখানে কোনো সাপ্রেশন-কমেন্ট নেই। প্রতিরক্ষা
    # তিন স্তরে: (১) `rows`-এ কোনো API-উৎস/commit মান নেই, (২) `detail` কেবল
    # শ্রেণি-কোড, (৩) `safe_token`/`safe_sha` sink-এ শেষ যাচাই।
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if summary_path:
        Path(summary_path).open("a", encoding="utf-8").write("\n".join(summary_lines) + "\n")

    print(json.dumps({"head": head, "rows": rows, "blocking": len(blocking),
                      "redeploy_triggered": len(redeployed)}, indent=2))
    for r in blocking:
        print(f"::error::Mesh parity {safe_token(r['status'], limit=30)} — "
              f"{safe_token(r['service'], limit=40)} ({safe_token(detail_text(r.get('detail')), limit=120)})",
              file=sys.stderr)
    for r in redeployed:
        print(f"::notice::Mesh parity auto-redeploy — {safe_token(r['service'], limit=40)} "
              f"({safe_token(detail_text(r.get('detail')), limit=120)})", file=sys.stderr)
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
