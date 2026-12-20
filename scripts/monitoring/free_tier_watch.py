#!/usr/bin/env python3
"""free_tier_watch.py — free-tier limits and repository-evidence report (#1506 follow-up).

বাংলা মন্তব্য: এই স্ক্রিপ্ট LIMIT ও FEATURE evidence আলাদা করে দেখায়:
  ১. LIMIT — সীমা পার বা কাছে এসেছে; unavailable/partial হলে UNKNOWN দেখায়।
  ২. FEATURE — source/config-এ text reference পাওয়া গেছে কি না; deployment বা live use নয়।
কোনো estimate-কে provider counter হিসেবে দেখায় না; source অনুযায়ী label দেয়।
(আগের `scripts/ops/free-tier-health-check.sh` hardcoded নকল সংখ্যা দেখাত,
তাই এটি সেটির জায়গা নিয়েছে।)

Measurements and where each number comes from (``source`` column):

* ``static`` — repository declarations only: cron trigger upper bounds,
  keep-warm projections, and source-text feature candidates.
* ``estimate`` — derived from provider API listings, not a provider usage
  counter (currently Render always-on hours and deploy-duration minutes).
* ``live`` — provider-reported objects/counters or read-only database values
  (Cloudflare scripts/schedules/analytics/Pages deployments and Supabase
  database/storage queries). Collection failures are reported as ``UNKNOWN``.
* ``lower_bound`` — a provider listing hit the collector's pagination cap; the
  value is a known minimum, not an exact total. Below the warning threshold,
  the level stays ``UNKNOWN`` because the remainder was not observed.
* ``unknown`` — the collector could not establish a value; see the finding detail.

A live value replaces a static estimate only for the same limit **and scope**.
Repository feature matches indicate code presence, never live entitlement or use.

Limits, thresholds, account env names and the feature catalogue live in
``config/free_tier_policy.json`` (with the official source URL per limit).

Usage:
    python scripts/monitoring/free_tier_watch.py              # static only
    python scripts/monitoring/free_tier_watch.py --live       # + provider APIs
    python scripts/monitoring/free_tier_watch.py --live --json out.json \
        --summary "$GITHUB_STEP_SUMMARY" --annotate --telegram-state state.json

Exit codes: 0 report written (warnings are reported, not failed) ·
2 ``--strict`` and at least one CRIT limit · 3 internal error.
"""

from __future__ import annotations

import argparse
import calendar
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from cloudflare_accounts import load_config as load_cf_config  # noqa: E402
from cloudflare_accounts import placement_by_account, resolve_account  # noqa: E402

POLICY_PATH = ROOT / "config" / "free_tier_policy.json"
CF_API = "https://api.cloudflare.com/client/v4"
LEVEL_ORDER = {"CRIT": 0, "WARN": 1, "UNKNOWN": 2, "OK": 3}
RENOTIFY_AFTER = dt.timedelta(days=7)

# HTTP transport is injectable so the tests never touch the network.
Transport = Callable[[str, str, dict, bytes | None], Any]


def default_transport(method: str, url: str, headers: dict, body: bytes | None) -> Any:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:  # nosec B310 - fixed https hosts
        payload = resp.read().decode("utf-8")
    return json.loads(payload) if payload else None


# ── policy & findings ────────────────────────────────────────────────────────


def load_policy(path: Path = POLICY_PATH, cf_config: dict | None = None) -> dict:
    policy = json.loads(path.read_text(encoding="utf-8"))
    policy["cloudflare"] = cf_config if cf_config is not None else load_cf_config()
    return policy


def level_for(pct: float | None, thresholds: dict) -> str:
    if pct is None:
        return "UNKNOWN"
    if pct >= thresholds["crit_pct"]:
        return "CRIT"
    if pct >= thresholds["warn_pct"]:
        return "WARN"
    return "OK"


def render_hours_level(always_on: int, sleep_capable: int, policy: dict) -> str:
    """Render free hours are a monthly *capacity*: one always-on service (24 x 31 = 744h)
    fits the 750h workspace pool by design, so % of the pool is not the signal.

    OK   — at most ``max_always_on`` (1) service is kept awake and nothing else shares the pool.
    WARN — 1 always-on service plus sleep-capable free services in the same workspace: they
           share the remaining ~6h, and any wake-up beyond that suspends the whole workspace.
    CRIT — 2+ always-on services: the projection exceeds the pool (2 x 744h > 750h).
    """
    max_on = policy["limits"]["render.instance_hours_workspace_month"].get("max_always_on", 1)
    if always_on > max_on:
        return "CRIT"
    if always_on == max_on and sleep_capable > 0:
        return "WARN"
    return "OK"


def render_hours_note(always_on: int, sleep_capable: int, month_hours: int, policy: dict) -> str:
    pool = policy["limits"]["render.instance_hours_workspace_month"]["limit"]
    level = render_hours_level(always_on, sleep_capable, policy)
    if level == "CRIT":
        return (f"Rule: more than 1 always-on service per workspace — {always_on} x {month_hours}h "
                f"> {pool}h; move all but one to another workspace/key or stop keeping them warm.")
    if level == "WARN":
        return (f"Rule: 1 always-on service leaves only {pool - month_hours}h this month for the other "
                f"{sleep_capable} free service(s) in the same workspace.")
    return f"Rule: at most 1 always-on service per workspace fits the {pool}h pool (OK by design)."


def limit_finding(policy: dict, limit_id: str, scope: str, used: float | None,
                  source: str, detail: str = "", level: str | None = None,
                  *, scope_key: str | None = None,
                  covers_scopes: tuple[str, ...] = ()) -> dict:
    spec = policy["limits"][limit_id]
    pct = None if used is None else round(used * 100.0 / spec["limit"], 1)
    resolved_level = level
    if resolved_level is None:
        resolved_level = level_for(pct, policy["thresholds"])
        if source == "lower_bound" and resolved_level == "OK":
            resolved_level = "UNKNOWN"
    finding = {
        "axis": "LIMIT",
        "id": limit_id,
        "scope": scope,
        "used": used,
        "limit": spec["limit"],
        "unit": spec["unit"],
        "pct": pct,
        "level": resolved_level,
        "source": source,
        "detail": detail,
        "on_exceed": spec["on_exceed"],
        "reference": spec["source"],
    }
    if scope_key:
        finding["scope_key"] = scope_key
    if covers_scopes:
        finding["covers_scopes"] = list(covers_scopes)
    return finding


def unknown_finding(policy: dict, limit_id: str, scope: str, reason: str,
                    *, scope_key: str | None = None) -> dict:
    return limit_finding(policy, limit_id, scope, None, "unknown", reason,
                         scope_key=scope_key)


def unknown_findings(policy: dict, limit_ids: tuple[str, ...], scope: str,
                     reason: str) -> list[dict]:
    """Emit an explicit UNKNOWN row for every metric a failed collector owns."""
    return [unknown_finding(policy, limit_id, scope, reason) for limit_id in limit_ids]


# ── static: repository scan ──────────────────────────────────────────────────


def tracked_files(root: Path) -> list[str]:
    try:  # nosec B603 - git ls-files static list-argv, shell=False
        out = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True,# nosec B603 B607 - static list-argv tool call, shell=False  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
                             text=True, check=True).stdout
        return [line for line in out.splitlines() if line]
    except (OSError, subprocess.CalledProcessError):
        return [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()]


def parse_wrangler(text: str) -> dict:
    """Minimal wrangler.toml reader: name, account_id and the cron list."""
    name = re.search(r'^name\s*=\s*"([^"]+)"', text, re.M)
    account = re.search(r'^account_id\s*=\s*"([^"]+)"', text, re.M)
    crons_block = re.search(r"^crons\s*=\s*\[([^\]]*)\]", text, re.M)
    crons = re.findall(r'"([^"]+)"', crons_block.group(1)) if crons_block else []
    return {"name": name.group(1) if name else "?",
            "account": account.group(1) if account else "primary",
            "crons": crons}


def static_cron_findings(policy: dict, root: Path, files: list[str]) -> list[dict]:
    placement = policy["cloudflare"]["workers"]
    per_account: dict[str, list[str]] = {}
    for rel in files:
        if not rel.endswith("wrangler.toml"):
            continue
        info = parse_wrangler((root / rel).read_text(encoding="utf-8", errors="replace"))
        spec = placement.get(info["name"], {})
        for label in [spec.get("account", info["account"]), *spec.get("replicas", [])]:
            for cron in info["crons"]:
                per_account.setdefault(label, []).append(f"{info['name']} ({cron})")
    return [
        limit_finding(policy, "cloudflare.cron_triggers_account", f"cloudflare:{acct}",
                      len(items), "static",
                      "Declared in repo wrangler.toml files, placed per config/cloudflare_accounts.json "
                      "(upper bound; a Worker that is not deployed still counts here): " + ", ".join(items))
        for acct, items in sorted(per_account.items())
    ]


def parse_service_registry(text: str) -> dict[str, dict]:
    """Minimal reader for config/service_registry.yaml (no PyYAML dependency)."""
    services: dict[str, dict] = {}
    in_services = False
    current: dict | None = None
    for line in text.splitlines():
        if re.match(r"^services:\s*$", line):
            in_services = True
            continue
        if in_services and re.match(r"^\S", line):
            break
        if not in_services:
            continue
        head = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if head:
            current = services.setdefault(head.group(1), {})
            continue
        field = re.match(r'^    ([a-z_]+):\s*"?([^"#]*?)"?\s*$', line)
        if current is not None and field and field.group(2):
            current[field.group(1)] = field.group(2)
    return services


def keepwarm_hosts(text: str) -> set[str]:
    return set(re.findall(r'url:\s*"https://([^/"]+)', text))


def hours_in_month(now: dt.datetime) -> int:
    return calendar.monthrange(now.year, now.month)[1] * 24


def static_render_findings(policy: dict, root: Path, now: dt.datetime) -> list[dict]:
    cfg = policy["render"]
    services = parse_service_registry((root / cfg["service_registry"]).read_text(encoding="utf-8"))
    warm = keepwarm_hosts((root / cfg["keepwarm_worker"]).read_text(encoding="utf-8"))
    month_hours = hours_in_month(now)
    key_positions = {name: position for position, name in enumerate(cfg["api_key_envs"], start=1)}
    groups: dict[str, list[str]] = {}
    cold: dict[str, list[str]] = {}
    for name, svc in services.items():
        if svc.get("platform") != "render" or svc.get("plan") != "free":
            continue
        key = svc.get("canonical_api_key_env", "unknown-key")
        host = re.sub(r"^https://", "", svc.get("production_url", "")).split("/")[0]
        (groups if host in warm else cold).setdefault(key, []).append(name)
    findings = []
    # Scope is labelled by the services sharing one Render key, never by the key's env
    # name: CodeQL treats values read from ``*api_key*`` fields as secrets (py/clear-text-logging).
    for key in sorted(set(groups) | set(cold)):
        hot = groups.get(key, [])
        sleepy = cold.get(key, [])
        label = "+".join(sorted(hot + sleepy))
        detail = (f"Projection: {len(hot)} service(s) kept awake 24/7 by the keep-warm cron "
                  f"({', '.join(hot) or 'none'}) x {month_hours}h this month. "
                  "Assumes one Render workspace per API key (unverified without --live).")
        if sleepy:
            detail += f" Also in this workspace (sleep when idle, hours unknown): {', '.join(sleepy)}."
        detail += " " + render_hours_note(len(hot), len(sleepy), month_hours, policy)
        scope_key = (f"render:key#{key_positions[key]}" if key in key_positions else f"render:{label}")
        findings.append(limit_finding(policy, "render.instance_hours_workspace_month",
                                      f"render:{label}", len(hot) * month_hours, "static", detail,
                                      level=render_hours_level(len(hot), len(sleepy), policy),
                                      scope_key=scope_key))
    return findings


def scan_features(policy: dict, root: Path, files: list[str]) -> list[dict]:
    """Report repository text evidence without inferring deployed feature use."""
    findings = []
    for feat in policy["unused_features"]:
        pattern = re.compile(feat["pattern"], re.M)
        candidates = [f for f in files if any(fnmatch.fnmatch(f, g) for g in feat["globs"])]
        hit = None
        for rel in candidates:
            try:
                text = (root / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if pattern.search(text):
                hit = rel
                break
        findings.append({
            "axis": "FEATURE",
            "id": feat["id"],
            "title": feat["title"],
            "free_allowance": feat["free_allowance"],
            "benefit": feat["benefit"],
            "source": "static",
            "status": "CODE_REFERENCE_FOUND" if hit else "NO_REPOSITORY_REFERENCE",
            "detail": (f"Text match in {hit}; deployment and live use are unverified."
                       if hit else "No matching text in policy-scoped tracked files; entitlement and live use are unverified."),
        })
    return findings


def scan_unused(policy: dict, root: Path, files: list[str]) -> list[dict]:
    """Compatibility helper: return only no-repository-reference candidates."""
    return [f for f in scan_features(policy, root, files) if f["status"] == "NO_REPOSITORY_REFERENCE"]


def static_idle_accounts(policy: dict, root: Path, files: list[str]) -> list[dict]:
    """Find secondary accounts with no repository deploy target; not live idleness."""
    workflows = "\n".join((root / f).read_text(encoding="utf-8", errors="replace")
                          for f in files if f.startswith(".github/workflows/"))
    placed = placement_by_account(policy["cloudflare"])
    idle = []
    for acct in policy["cloudflare"]["accounts"][1:]:
        if acct["label"] not in placed and acct["account_id_env"] not in workflows:
            idle.append({"axis": "UNUSED", "id": f"cloudflare.account.{acct['label']}",
                         "title": f"No repository deploy target for Cloudflare account '{acct['label']}'",
                         "free_allowance": "100k Worker requests/day, 5 cron triggers, KV/D1/R2 quotas",
                         "benefit": "Potential failover copy of the edge gateway, or host keep-warm/cron "
                                    "Workers so account 1 keeps cron headroom.",
                         "source": "static",
                         "detail": "No placement/workflow reference found in the repository; live account state was not checked."})
    return idle


# ── live: Cloudflare ─────────────────────────────────────────────────────────


def cf_headers(policy: dict, label: str, env: dict) -> dict | None:
    return resolve_account(policy["cloudflare"], label, env).headers or None


def _cf_response(transport: Transport, headers: dict, path: str) -> dict:
    data = transport("GET", f"{CF_API}{path}", headers, None)
    if not isinstance(data, dict) or not data.get("success", False):
        raise RuntimeError(f"Cloudflare API {path} returned success=false")
    return data


def _cf_get(transport: Transport, headers: dict, path: str) -> Any:
    return _cf_response(transport, headers, path).get("result")


def _cf_list_all(transport: Transport, headers: dict, path: str,
                 page_size: int = 100, max_pages: int = 20) -> tuple[list[dict], bool]:
    """Collect a Cloudflare paginated list; report false when the page budget caps it."""
    collected: list[dict] = []
    seen_pages: set[str] = set()
    for page in range(1, max_pages + 1):
        separator = "&" if "?" in path else "?"
        query = urllib.parse.urlencode({"page": page, "per_page": page_size})
        data = _cf_response(transport, headers, f"{path}{separator}{query}")
        result = data.get("result")
        if not isinstance(result, list):
            raise RuntimeError(f"Cloudflare API {path} returned a non-list result")
        if not result:
            return collected, True
        signature = hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()
        if signature in seen_pages:
            return collected, False
        seen_pages.add(signature)
        collected.extend(result)
        info = data.get("result_info") or {}
        total_pages = info.get("total_pages") if isinstance(info, dict) else None
        if total_pages is not None:
            try:
                if page >= int(total_pages):
                    return collected, True
            except (TypeError, ValueError):
                pass
        elif len(result) < page_size:
            return collected, True
    return collected, False


CF_USAGE_QUERY = """query($a: String!, $s: Time!, $e: Time!, $d: Date!) {
  viewer { accounts(filter: {accountTag: $a}) {
    w: workersInvocationsAdaptive(limit: 10000, filter: {datetime_geq: $s, datetime_lt: $e}) { sum { requests } }
    kv: kvOperationsAdaptiveGroups(limit: 100, filter: {date: $d}) { sum { requests } dimensions { actionType } }
  } }
}"""


def live_cloudflare(policy: dict, env: dict, transport: Transport, now: dt.datetime) -> tuple[list[dict], list[dict]]:
    limits: list[dict] = []
    unused: list[dict] = []
    day_end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_start = day_end - dt.timedelta(days=1)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    script_limit_ids = ("cloudflare.workers_per_account", "cloudflare.cron_triggers_account")
    analytics_limit_ids = (
        "cloudflare.workers_requests_day", "cloudflare.kv_reads_day", "cloudflare.kv_writes_day"
    )
    for acct in policy["cloudflare"]["accounts"]:
        scope = f"cloudflare:{acct['label']}"
        account_id = env.get(acct["account_id_env"])
        headers = cf_headers(policy, acct["label"], env)
        if not account_id or not headers:
            reason = f"{acct['account_id_env']} or its credential is not set"
            limits += unknown_findings(policy, script_limit_ids + analytics_limit_ids +
                                       ("cloudflare.pages_builds_month",), scope, reason)
            continue

        try:
            scripts, scripts_complete = _cf_list_all(
                transport, headers, f"/accounts/{account_id}/workers/scripts")
            listed_names = [item.get("id") for item in scripts
                            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]]
            names = list(dict.fromkeys(listed_names))
            malformed = len(names) != len(scripts)
            scripts_complete = scripts_complete and not malformed
            count_source = "live" if scripts_complete else "lower_bound"
            count_detail = ", ".join(names) or "no scripts returned"
            if not scripts_complete:
                count_detail += "; script inventory reached a page cap or contained malformed rows"
            limits.append(limit_finding(
                policy, "cloudflare.workers_per_account", scope, len(names), count_source, count_detail))

            cron_names: list[str] = []
            schedule_error: str | None = None
            for name in names:
                encoded_name = urllib.parse.quote(name, safe="")
                try:
                    sched = _cf_get(
                        transport, headers,
                        f"/accounts/{account_id}/workers/scripts/{encoded_name}/schedules",
                    ) or {}
                    schedule_rows = sched.get("schedules")
                    if not isinstance(schedule_rows, list):
                        raise RuntimeError("schedule result was not a list")
                    for schedule in schedule_rows:
                        if not isinstance(schedule, dict) or not schedule.get("cron"):
                            raise RuntimeError("schedule row missing cron expression")
                        cron_names.append(f"{name} ({schedule['cron']})")
                except Exception as exc:  # noqa: BLE001
                    schedule_error = f"schedule listing failed for a script: {type(exc).__name__}"
                    break
            if schedule_error:
                limits.append(unknown_finding(policy, "cloudflare.cron_triggers_account", scope,
                                              schedule_error))
            else:
                cron_source = "live" if scripts_complete else "lower_bound"
                cron_detail = ", ".join(cron_names) or "no cron triggers returned"
                if not scripts_complete:
                    cron_detail += "; script inventory is incomplete"
                limits.append(limit_finding(policy, "cloudflare.cron_triggers_account", scope,
                                            len(cron_names), cron_source, cron_detail))

            if scripts_complete and not names:
                unused.append({"axis": "UNUSED", "id": f"cloudflare.account.{acct['label']}",
                               "title": f"No Worker scripts visible in Cloudflare account '{acct['label']}'",
                               "free_allowance": "100k Worker requests/day, 5 cron triggers, KV/D1/R2 quotas",
                               "benefit": "Potential failover copy of the edge gateway, or host keep-warm/cron Workers.",
                               "source": "live",
                               "detail": "No scripts were returned to this credential; live entitlement and account-wide visibility were not verified."})
        except Exception as exc:  # noqa: BLE001 - reported, never hidden
            reason = f"script listing failed: {type(exc).__name__}"
            limits += unknown_findings(policy, script_limit_ids, scope, reason)

        try:
            body = json.dumps({"query": CF_USAGE_QUERY, "variables": {
                "a": account_id, "s": day_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "e": day_end.strftime("%Y-%m-%dT%H:%M:%SZ"), "d": day_start.strftime("%Y-%m-%d")}}).encode()
            data = transport("POST", f"{CF_API}/graphql", headers, body) or {}
            if data.get("errors"):
                raise RuntimeError("Cloudflare GraphQL returned errors")
            accounts = ((data.get("data") or {}).get("viewer") or {}).get("accounts") or []
            if len(accounts) != 1 or not isinstance(accounts[0], dict):
                raise RuntimeError("GraphQL returned no unique account row")
            row = accounts[0]
            day = day_start.strftime("%Y-%m-%d")

            worker_groups = row.get("w")
            if not isinstance(worker_groups, list):
                limits.append(unknown_finding(policy, "cloudflare.workers_requests_day", scope,
                                              "GraphQL response omitted Worker invocation rows"))
            else:
                requests = 0
                worker_rows_valid = True
                for group in worker_groups:
                    count = ((group.get("sum") or {}).get("requests")
                             if isinstance(group, dict) else None)
                    if not isinstance(count, (int, float)):
                        worker_rows_valid = False
                        break
                    requests += count
                if not worker_rows_valid:
                    limits.append(unknown_finding(
                        policy, "cloudflare.workers_requests_day", scope,
                        "Worker analytics contained a malformed invocation row",
                    ))
                else:
                    capped = len(worker_groups) >= 10000
                    source = "lower_bound" if capped else "live"
                    detail = f"Previous completed UTC day: {day}; Worker invocation rows={len(worker_groups)}."
                    if capped:
                        detail += " Query row limit reached; count may be incomplete."
                    limits.append(limit_finding(policy, "cloudflare.workers_requests_day", scope,
                                                requests, source, detail))

            kv_groups = row.get("kv")
            if not isinstance(kv_groups, list):
                limits += unknown_findings(
                    policy, ("cloudflare.kv_reads_day", "cloudflare.kv_writes_day"), scope,
                    "GraphQL response omitted KV operation rows",
                )
            else:
                kv_reads = kv_writes = 0
                unknown_action = False
                for group in kv_groups:
                    if not isinstance(group, dict):
                        unknown_action = True
                        break
                    action = (group.get("dimensions") or {}).get("actionType")
                    count = (group.get("sum") or {}).get("requests")
                    if not isinstance(count, (int, float)):
                        unknown_action = True
                        break
                    if action == "read":
                        kv_reads += count
                    elif action in {"write", "delete", "list"}:
                        kv_writes += count
                    else:
                        unknown_action = True
                        break
                if unknown_action:
                    limits += unknown_findings(
                        policy, ("cloudflare.kv_reads_day", "cloudflare.kv_writes_day"), scope,
                        "KV analytics contained an unrecognized action or malformed row",
                    )
                else:
                    capped = len(kv_groups) >= 100
                    source = "lower_bound" if capped else "live"
                    detail = f"Previous completed UTC day: {day}; KV Analytics result rows={len(kv_groups)}."
                    if capped:
                        detail += " Query row limit reached; counts may be incomplete."
                    limits.append(limit_finding(policy, "cloudflare.kv_reads_day", scope,
                                                kv_reads, source, detail))
                    limits.append(limit_finding(policy, "cloudflare.kv_writes_day", scope,
                                                kv_writes, source, detail))
        except Exception as exc:  # noqa: BLE001
            reason = f"GraphQL analytics failed: {type(exc).__name__}"
            limits += unknown_findings(policy, analytics_limit_ids, scope, reason)

        try:
            projects, projects_complete = _cf_list_all(
                transport, headers, f"/accounts/{account_id}/pages/projects")
            builds = 0
            truncated = not projects_complete
            for project in projects:
                if not isinstance(project, dict) or not project.get("name"):
                    truncated = True
                    continue
                project_name = urllib.parse.quote(str(project["name"]), safe="")
                for page in range(1, 21):
                    deployments = _cf_get(
                        transport, headers,
                        f"/accounts/{account_id}/pages/projects/{project_name}/deployments"
                        f"?page={page}&per_page=25",
                    )
                    if not isinstance(deployments, list):
                        raise RuntimeError("Pages deployments result was not a list")
                    for deployment in deployments:
                        created = (_parse_ts(str(deployment.get("created_on")))
                                   if isinstance(deployment, dict) and deployment.get("created_on") else None)
                        if created is None:
                            truncated = True
                        elif created >= month_start:
                            builds += 1
                    # Do not assume a sort order when filtering by month; exhaust short pages.
                    if len(deployments) < 25:
                        break
                    if page == 20:
                        truncated = True
            source = "lower_bound" if truncated else "live"
            detail = (f"{len(projects)} Pages project(s), deployments since {month_start:%Y-%m-%d}. "
                      f"{'At least ' if truncated else ''}{builds} deployment(s).")
            if truncated:
                detail += " One or more project lists hit a page cap or returned malformed inventory."
            limits.append(limit_finding(policy, "cloudflare.pages_builds_month", scope, builds,
                                        source, detail))
        except Exception as exc:  # noqa: BLE001
            limits.append(unknown_finding(policy, "cloudflare.pages_builds_month", scope,
                                          f"Pages listing failed: {type(exc).__name__}"))
    return limits, unused


# ── live: Render ─────────────────────────────────────────────────────────────


def _parse_ts(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=dt.timezone.utc) if parsed.tzinfo is None else parsed


def _render_list_page(transport: Transport, path: str, headers: dict,
                      page_size: int = 100) -> tuple[list[dict], bool]:
    """Read one bounded Render page without guessing the API's continuation cursor.

    The transport exposes JSON bodies only, not response headers. Until the
    continuation token is available, a full page is reported as incomplete
    instead of constructing an unverified cursor from a record ID.
    """
    url = f"https://api.render.com/v1{path}?{urllib.parse.urlencode({'limit': page_size})}"
    page = transport("GET", url, headers, None)
    if page is None:
        page = []
    if not isinstance(page, list):
        raise RuntimeError("Render list endpoint returned a non-list payload")
    return page, len(page) < page_size


def live_render(policy: dict, env: dict, transport: Transport, now: dt.datetime, root: Path) -> list[dict]:
    cfg = policy["render"]
    warm = keepwarm_hosts((root / cfg["keepwarm_worker"]).read_text(encoding="utf-8"))
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_hours = hours_in_month(now)
    workspaces: dict[str, dict] = {}
    missing_keys: list[tuple[int, str]] = []
    failed_keys: list[tuple[int, str]] = []
    empty_keys: list[int] = []
    incomplete_keys: set[int] = set()
    configured_keys = cfg["api_key_envs"]
    # Report only the key's position in policy.api_key_envs, never its env name or value.
    for position, key_env in enumerate(configured_keys, start=1):
        key = env.get(key_env)
        if not key:
            missing_keys.append((position, "credential is not set"))
            continue
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
        try:
            items, complete = _render_list_page(transport, "/services", headers)
        except Exception as exc:  # noqa: BLE001
            failed_keys.append((position, f"service listing failed: {type(exc).__name__}"))
            continue
        if not complete:
            incomplete_keys.add(position)
        if not items:
            empty_keys.append(position)
        for item in items:
            svc = item.get("service", item) if isinstance(item, dict) else None
            if not isinstance(svc, dict) or not svc.get("id"):
                incomplete_keys.add(position)
                continue
            owner = str(svc.get("ownerId") or f"unknown-key#{position}")
            ws = workspaces.setdefault(owner, {"keys": set(), "services": {}, "headers": headers})
            ws["keys"].add(position)
            ws["services"][svc["id"]] = svc

    findings: list[dict] = []
    represented_keys: set[int] = set()
    for owner, ws in sorted(workspaces.items()):
        keys = sorted(ws["keys"])
        represented_keys.update(keys)
        scope = f"render:{owner} ({'/'.join(f'key#{n}' for n in keys)})"
        scope_key = f"render:workspace:{owner}"
        covers_scopes = tuple(f"render:key#{position}" for position in keys)
        service_rows = list(ws["services"].values())
        unclassified = [
            s for s in service_rows
            if not isinstance(s.get("serviceDetails"), dict)
            or not s["serviceDetails"].get("plan")
            or (s["serviceDetails"].get("plan") == "free" and not s["serviceDetails"].get("url"))
        ]
        free = [s for s in service_rows
                if (s.get("serviceDetails") or {}).get("plan") == "free" and s.get("suspended") != "suspended"]
        hot = [s for s in free if re.sub(r"^https://", "", (s.get("serviceDetails") or {}).get("url", "")) in warm]
        sleepy = [s.get("name", "?") for s in free if s not in hot]
        inventory_incomplete = bool(set(keys) & incomplete_keys) or bool(unclassified)
        detail = (f"Estimate: {len(hot)} listed free service(s) matched to keep-warm "
                  f"({', '.join(s.get('name', '?') for s in hot) or 'none'}) x {month_hours}h; "
                  "instance-hour usage is not provider-reported.")
        if sleepy:
            detail += f" Also listed in this workspace (sleep when idle; actual hours unknown): {', '.join(sleepy)}."
        if inventory_incomplete:
            detail += " Known listed rows: " + render_hours_note(len(hot), len(sleepy), month_hours, policy)
            detail += " Service inventory hit the 100-item page cap, had unclassified rows, or contained malformed rows; projection may omit services."
        else:
            detail += " " + render_hours_note(len(hot), len(sleepy), month_hours, policy)
        hours_level = render_hours_level(len(hot), len(sleepy), policy)
        if inventory_incomplete and hours_level == "OK":
            hours_level = "UNKNOWN"
        findings.append(limit_finding(
            policy, "render.instance_hours_workspace_month", scope, len(hot) * month_hours,
            "lower_bound" if inventory_incomplete else "estimate", detail, level=hours_level,
            scope_key=scope_key, covers_scopes=covers_scopes,
        ))

        minutes = 0.0
        deploys_complete = not inventory_incomplete
        deploy_notes: list[str] = []
        if inventory_incomplete:
            deploy_notes.append("service inventory is incomplete")
        try:
            for svc in free:
                service_id = urllib.parse.quote(str(svc["id"]), safe="")
                deploys, complete = _render_list_page(
                    transport, f"/services/{service_id}/deploys", ws["headers"])
                if not complete:
                    deploys_complete = False
                    deploy_notes.append("deploy list reached the 100-item page cap")
                for item in deploys:
                    dep = item.get("deploy", item) if isinstance(item, dict) else None
                    if not isinstance(dep, dict):
                        deploys_complete = False
                        deploy_notes.append("malformed deploy row")
                        continue
                    start = _parse_ts(dep.get("createdAt"))
                    end = _parse_ts(dep.get("finishedAt"))
                    if start is None:
                        deploys_complete = False
                        deploy_notes.append("deploy row has no parseable createdAt")
                        continue
                    if start >= month_start:
                        if end is None or end < start:
                            deploys_complete = False
                            deploy_notes.append("current-month deploy has no valid finishedAt")
                            continue
                        minutes += (end - start).total_seconds() / 60.0
            pipeline_level = level_for(
                round(minutes * 100.0 / policy["limits"]["render.pipeline_minutes_month"]["limit"], 1),
                policy["thresholds"],
            )
            if not deploys_complete and pipeline_level == "OK":
                pipeline_level = "UNKNOWN"
            pipeline_detail = (
                "Approximate sum of listed createdAt-to-finishedAt deploy durations; "
                "not a Render-reported build-minute counter."
            )
            if not deploys_complete:
                pipeline_detail += " Incomplete listing/rows: " + "; ".join(sorted(set(deploy_notes))) + "."
            findings.append(limit_finding(
                policy, "render.pipeline_minutes_month", scope, round(minutes, 1), "estimate",
                pipeline_detail, level=pipeline_level, scope_key=scope_key,
                covers_scopes=covers_scopes,
            ))
        except Exception as exc:  # noqa: BLE001
            findings.append(unknown_finding(
                policy, "render.pipeline_minutes_month", scope,
                f"deploy listing failed: {type(exc).__name__}", scope_key=scope_key,
            ))

    for position in empty_keys:
        scope = f"render:key#{position}"
        scope_key = scope
        findings.append(limit_finding(
            policy, "render.instance_hours_workspace_month", scope, 0, "estimate",
            "Render service listing returned no services for this key; this is not a provider usage counter.",
            scope_key=scope_key,
        ))
        findings.append(limit_finding(
            policy, "render.pipeline_minutes_month", scope, 0, "estimate",
            "No services were listed for this key; no deploy-duration estimate is available.",
            scope_key=scope_key,
        ))

    for position, reason in [*missing_keys, *failed_keys]:
        scope = f"render:key#{position}"
        findings += [
            unknown_finding(policy, limit_id, scope, reason, scope_key=scope)
            for limit_id in ("render.instance_hours_workspace_month", "render.pipeline_minutes_month")
        ]

    for position in sorted(incomplete_keys - represented_keys):
        scope = f"render:key#{position}"
        reason = "Service listing was incomplete and returned no usable workspace identity."
        findings += [
            unknown_finding(policy, limit_id, scope, reason, scope_key=scope)
            for limit_id in ("render.instance_hours_workspace_month", "render.pipeline_minutes_month")
        ]

    if not configured_keys:
        findings += unknown_findings(
            policy,
            ("render.instance_hours_workspace_month", "render.pipeline_minutes_month"),
            "render:api", "no Render API key env vars are configured in policy",
        )
    return findings


# ── live: Supabase ───────────────────────────────────────────────────────────


def _psql_scalar(url: str, sql: str) -> float:
    # বাংলা মন্তব্য: psql list-argv কল — shell=False, url/sql শুধু অভ্যন্তরীণ কনফিগ থেকে
    # (owner-owned DB config); nosec B603/B607 প্রমাণ নিচে।
    out = subprocess.run(["psql", url, "-Atqc", sql], capture_output=True, text=True, timeout=30)  # nosec B603 B607 - static list-argv psql call with internal config, shell=False
    if out.returncode != 0:
        raise RuntimeError((out.stderr or "psql failed").strip().splitlines()[-1][:160])
    return float(out.stdout.strip() or 0)


def live_supabase(policy: dict, env: dict, psql: Callable[[str, str], float] = _psql_scalar) -> list[dict]:
    limit_ids = ("supabase.db_size_mb", "supabase.storage_mb")
    url = next((env[n] for n in policy["supabase"]["db_url_envs"] if env.get(n)), None)
    if not url:
        return unknown_findings(policy, limit_ids, "supabase", "DB_SCHEMA_CHECK_URL is not set")
    if psql is _psql_scalar and not shutil.which("psql"):
        return unknown_findings(policy, limit_ids, "supabase", "psql client is not installed")
    findings = []
    for limit_id, sql in (
        ("supabase.db_size_mb", "select pg_database_size(current_database())"),
        ("supabase.storage_mb", "select coalesce(sum((metadata->>'size')::bigint),0) from storage.objects"),
    ):
        try:
            findings.append(limit_finding(policy, limit_id, "supabase",
                                          round(psql(url, sql) / (1024 * 1024), 1), "live"))
        except Exception as exc:  # noqa: BLE001
            findings.append(unknown_finding(policy, limit_id, "supabase", f"{type(exc).__name__}: {exc}"))
    return findings


# ── merge, render, notify ────────────────────────────────────────────────────


def merge_limits(static: list[dict], live: list[dict]) -> list[dict]:
    """Replace static rows only when a non-UNKNOWN measurement covers their scope.

    ``scope_key`` is a stable identity when display scopes differ (e.g. static
    Render API-key groups versus live workspace IDs). A live row may explicitly
    list the static key scopes it covers; an unrelated scope never suppresses a
    static estimate just because the limit IDs match.
    """
    covered: set[tuple[str, str]] = set()
    for finding in live:
        if finding["level"] == "UNKNOWN":
            continue
        limit_id = finding["id"]
        identities = {finding["scope"], finding.get("scope_key", finding["scope"])}
        identities.update(finding.get("covers_scopes", []))
        covered.update((limit_id, identity) for identity in identities)

    def is_covered(finding: dict) -> bool:
        identities = {finding["scope"], finding.get("scope_key", finding["scope"])}
        return any((finding["id"], identity) in covered for identity in identities)

    rows = [finding for finding in static if not is_covered(finding)] + live
    return sorted(rows, key=lambda f: (LEVEL_ORDER[f["level"]], f["id"], f["scope"]))


def build_report(policy: dict, root: Path, now: dt.datetime, live: bool, env: dict,
                 transport: Transport = default_transport) -> dict:
    files = tracked_files(root)
    static_limits = static_cron_findings(policy, root, files) + static_render_findings(policy, root, now)
    feature_scan = scan_features(policy, root, files)
    unused = [f for f in feature_scan if f["status"] == "NO_REPOSITORY_REFERENCE"]
    live_limits: list[dict] = []
    live_observed_accounts: set[str] = set()
    if live:
        cf_limits, cf_unused = live_cloudflare(policy, env, transport, now)
        live_limits += cf_limits + live_render(policy, env, transport, now, root) + live_supabase(policy, env)
        unused += cf_unused
        live_observed_accounts = {
            row["scope"].removeprefix("cloudflare:")
            for row in cf_limits
            if row["id"] == "cloudflare.workers_per_account" and row["level"] != "UNKNOWN"
        }
    live_idle = {u["id"] for u in unused if u["id"].startswith("cloudflare.account.")}
    unused += [
        u for u in static_idle_accounts(policy, root, files)
        if u["id"] not in live_idle and u["id"].removeprefix("cloudflare.account.") not in live_observed_accounts
    ]
    return {"generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "mode": "live" if live else "static",
            "verified_on": policy["verified_on"], "thresholds": policy["thresholds"],
            "limits": merge_limits(static_limits, live_limits), "unused": unused,
            "feature_scan": feature_scan, "blind_spots": policy.get("blind_spots", [])}


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)


def to_markdown(report: dict) -> str:
    t = report["thresholds"]
    lines = [f"## Free-tier watch ({report['mode']}, {report['generated_at']})", "",
             f"Thresholds: WARN ≥ {t['warn_pct']}%, CRIT ≥ {t['crit_pct']}%, except Render instance hours: "
             "1 always-on service per workspace is OK, 1 + other free services is WARN, 2+ is CRIT. "
             f"Limits verified against official docs on {report['verified_on']}. "
             "Render `key#N` = N-th entry of `render.api_key_envs` in config/free_tier_policy.json.",
             "Sources: `static` = repository declaration; `estimate` = derived, not a provider usage counter; "
             "`lower_bound` = capped listing; `unknown` = measurement unavailable.", "",
             "### 1. Limits (crossed, approaching, or not measured)", "",
             "| Level | Limit | Scope | Used / Limit | % | Source | Detail |", "|---|---|---|---|---|---|---|"]
    for f in report["limits"]:
        detail = (f["detail"] + (f" — if exceeded: {f['on_exceed']}" if f["level"] in ("WARN", "CRIT") else ""))
        lines.append(f"| {f['level']} | [{f['id']}]({f['reference']}) | {f['scope']} | "
                     f"{_fmt(f['used'])} / {_fmt(f['limit'])} {f['unit']} | {_fmt(f['pct'])} | "
                     f"{f['source']} | {detail.replace('|', '/')} |")
    lines += ["", "### 2. Repository feature evidence (not a live-use inventory)", "",
              "A text match proves only repository code/config presence. No match does not prove the provider feature is unused.", "",
              "| Feature | Repository evidence | Free allowance | Potential benefit |", "|---|---|---|---|"]
    feature_ids = set()
    for feature in report.get("feature_scan", []):
        feature_ids.add(feature["id"])
        lines.append(f"| {feature['title']} | {feature['status']}: {feature['detail']} | "
                     f"{feature['free_allowance']} | {feature['benefit']} |")
    for observation in report["unused"]:
        if observation["id"] in feature_ids:
            continue
        lines.append(f"| {observation['title']} | {observation.get('source', 'unknown')}: "
                     f"{observation.get('detail', 'availability not verified')} | "
                     f"{observation['free_allowance']} | {observation['benefit']} |")
    lines += ["", "### 3. Not measured (blind spots)", ""]
    lines += [f"- **{b['id']}** — {b['detail']} Owner action: {b['owner_action']}" for b in report["blind_spots"]]
    return "\n".join(lines) + "\n"


def annotations(report: dict) -> list[str]:
    out = []
    for f in report["limits"]:
        if f["level"] in ("WARN", "CRIT"):
            out.append(f"::warning title=Free-tier {f['level']}: {f['id']}::{f['scope']} at "
                       f"{_fmt(f['pct'])}% ({_fmt(f['used'])}/{_fmt(f['limit'])} {f['unit']}). "
                       f"If exceeded: {f['on_exceed']}")
    if report["unused"]:
        names = ", ".join(u["id"] for u in report["unused"])
        out.append(f"::warning title=Unverified free-tier opportunities ({len(report['unused'])})::{names}. "
                   "Repository absence or limited API visibility does not prove live non-use.")
    return out


def alert_fingerprint(report: dict) -> str:
    keys = sorted(f"{f['id']}|{f['scope']}|{f['level']}" for f in report["limits"]
                  if f["level"] in ("WARN", "CRIT"))
    return hashlib.sha256("\n".join(keys).encode()).hexdigest() if keys else ""


def should_notify(report: dict, state: dict, now: dt.datetime) -> bool:
    """Notify on a new/changed set of limit warnings, else at most once a week."""
    fp = alert_fingerprint(report)
    if not fp:
        return False
    if fp != state.get("fingerprint"):
        return True
    last = _parse_ts(state.get("notified_at"))
    return last is None or now - last >= RENOTIFY_AFTER


def telegram_text(report: dict) -> str:
    rows = [f for f in report["limits"] if f["level"] in ("WARN", "CRIT")]
    lines = ["Free-tier watch: limit সতর্কতা"]
    lines += [f"- {f['level']} {f['id']} [{f['scope']}] {_fmt(f['pct'])}% — {f['on_exceed']}" for f in rows]
    if report["unused"]:
        lines.append(f"Repository/account observations: {len(report['unused'])}; details in the workflow summary. "
                     "These do not establish live provider usage.")
    return "\n".join(lines)[:4000]


def send_telegram(text: str, env: dict, transport: Transport) -> bool:
    token, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("Telegram not configured: TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID missing; alert left in the summary only.")
        return False
    body = json.dumps({"chat_id": chat, "text": text, "disable_web_page_preview": True}).encode()
    data = transport("POST", f"https://api.telegram.org/bot{token}/sendMessage",
                     {"Content-Type": "application/json"}, body) or {}
    return bool(data.get("ok"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true", help="also query provider APIs")
    parser.add_argument("--json", dest="json_path", help="write the machine-readable report here")
    parser.add_argument("--summary", help="append the markdown report to this file (GITHUB_STEP_SUMMARY)")
    parser.add_argument("--annotate", action="store_true", help="print GitHub ::warning annotations")
    parser.add_argument("--telegram-state", help="state file; enables Telegram alerts for limit warnings")
    parser.add_argument("--strict", action="store_true", help="exit 2 when any limit is CRIT")
    args = parser.parse_args(argv)
    try:
        now = dt.datetime.now(dt.timezone.utc)
        env = dict(os.environ)
        report = build_report(load_policy(), ROOT, now, args.live, env)
        markdown = to_markdown(report)
        print(markdown)
        if args.summary:
            with open(args.summary, "a", encoding="utf-8") as fh:
                fh.write(markdown)
        if args.json_path:
            Path(args.json_path).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        if args.annotate:
            print("\n".join(annotations(report)))
        if args.telegram_state:
            state_path = Path(args.telegram_state).expanduser()
            state = json.loads(state_path.read_text()) if state_path.exists() else {}
            if should_notify(report, state, now) and send_telegram(telegram_text(report), env, default_transport):
                state = {"fingerprint": alert_fingerprint(report), "notified_at": now.isoformat()}
                state_path.parent.mkdir(parents=True, exist_ok=True)
                state_path.write_text(json.dumps(state))
    except Exception as exc:  # noqa: BLE001 - surfaced as exit 3, never swallowed
        print(f"::error title=free_tier_watch failed::{type(exc).__name__}: {exc}")
        return 3
    if args.strict and any(f["level"] == "CRIT" for f in report["limits"]):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
