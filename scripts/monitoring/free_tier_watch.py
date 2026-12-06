#!/usr/bin/env python3
"""free_tier_watch.py — two-axis free-tier report (#1506 follow-up).

বাংলা মন্তব্য: এই স্ক্রিপ্ট দুই দিক থেকে free-tier দেখে:
  ১. LIMIT  — কোনো free-tier সীমা পার হয়েছে বা কাছে এসেছে (warn ≥70%, crit ≥90%)।
  ২. UNUSED — উপকারী free feature যা আমরা এখনো ব্যবহার করছি না (future planning)।
কখনো আন্দাজের সংখ্যা দেখায় না: মাপা না গেলে UNKNOWN বা BLIND দেখায়,
কারণসহ। (আগের `scripts/ops/free-tier-health-check.sh` hardcoded নকল সংখ্যা দেখাত,
তাই এটি সেটির জায়গা নিয়েছে।)

Measurements and where each number comes from (``source`` column):

* ``static`` — read from the repository only, no secrets needed:
  cron triggers declared in ``wrangler.toml`` files, Render instance hours
  projected from the keep-warm worker's target list, and the UNUSED feature
  scan driven by ``config/free_tier_policy.json``.
* ``live`` — read from a provider API when its credentials are present:
  Cloudflare (Worker scripts, cron schedules, Worker/KV requests for the last
  full UTC day, Pages builds this month) for every configured account,
  Render (services per workspace, build minutes this month), Supabase
  (database and storage size through a read-only connection and ``psql``).
  A live result replaces the static estimate for the same limit.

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
                  source: str, detail: str = "", level: str | None = None) -> dict:
    spec = policy["limits"][limit_id]
    pct = None if used is None else round(used * 100.0 / spec["limit"], 1)
    return {
        "axis": "LIMIT",
        "id": limit_id,
        "scope": scope,
        "used": used,
        "limit": spec["limit"],
        "unit": spec["unit"],
        "pct": pct,
        "level": level or level_for(pct, policy["thresholds"]),
        "source": source,
        "detail": detail,
        "on_exceed": spec["on_exceed"],
        "reference": spec["source"],
    }


def unknown_finding(policy: dict, limit_id: str, scope: str, reason: str) -> dict:
    return limit_finding(policy, limit_id, scope, None, "live", reason)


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
        findings.append(limit_finding(policy, "render.instance_hours_workspace_month",
                                      f"render:{label}", len(hot) * month_hours, "static", detail,
                                      level=render_hours_level(len(hot), len(sleepy), policy)))
    return findings


def scan_unused(policy: dict, root: Path, files: list[str]) -> list[dict]:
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
        if hit is None:
            findings.append({"axis": "UNUSED", "id": feat["id"], "title": feat["title"],
                             "free_allowance": feat["free_allowance"],
                             "benefit": feat["benefit"], "source": "static"})
    return findings


def static_idle_accounts(policy: dict, root: Path, files: list[str]) -> list[dict]:
    """A secondary Cloudflare account is idle when no Worker is placed on it
    (config/cloudflare_accounts.json) and no workflow references it."""
    workflows = "\n".join((root / f).read_text(encoding="utf-8", errors="replace")
                          for f in files if f.startswith(".github/workflows/"))
    placed = placement_by_account(policy["cloudflare"])
    idle = []
    for acct in policy["cloudflare"]["accounts"][1:]:
        if acct["label"] not in placed and acct["account_id_env"] not in workflows:
            idle.append({"axis": "UNUSED", "id": f"cloudflare.account.{acct['label']}",
                         "title": f"Cloudflare account '{acct['label']}' has no deploy target",
                         "free_allowance": "100k Worker requests/day, 5 cron triggers, KV/D1/R2 quotas",
                         "benefit": "Failover copy of the edge gateway, or host the keep-warm/cron "
                                    "Workers so account 1 keeps cron headroom.",
                         "source": "static"})
    return idle


# ── live: Cloudflare ─────────────────────────────────────────────────────────


def cf_headers(policy: dict, label: str, env: dict) -> dict | None:
    return resolve_account(policy["cloudflare"], label, env).headers or None


def _cf_get(transport: Transport, headers: dict, path: str) -> Any:
    data = transport("GET", f"{CF_API}{path}", headers, None)
    if not data or not data.get("success", False):
        raise RuntimeError(f"Cloudflare API {path} returned success=false")
    return data.get("result")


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
    for acct in policy["cloudflare"]["accounts"]:
        scope = f"cloudflare:{acct['label']}"
        account_id = env.get(acct["account_id_env"])
        headers = cf_headers(policy, acct["label"], env)
        if not account_id or not headers:
            limits.append(unknown_finding(policy, "cloudflare.workers_requests_day", scope,
                                          f"{acct['account_id_env']} or its credential is not set"))
            continue
        try:
            scripts = _cf_get(transport, headers, f"/accounts/{account_id}/workers/scripts") or []
            names = [s.get("id") for s in scripts if s.get("id")]
            crons = []
            for name in names:
                sched = _cf_get(transport, headers,
                                f"/accounts/{account_id}/workers/scripts/{name}/schedules") or {}
                crons += [f"{name} ({c.get('cron')})" for c in sched.get("schedules", [])]
            limits.append(limit_finding(policy, "cloudflare.workers_per_account", scope,
                                        len(names), "live", ", ".join(names)))
            limits.append(limit_finding(policy, "cloudflare.cron_triggers_account", scope,
                                        len(crons), "live", ", ".join(crons) or "no cron triggers"))
            if not names:
                unused.append({"axis": "UNUSED", "id": f"cloudflare.account.{acct['label']}",
                               "title": f"Cloudflare account '{acct['label']}' is reachable but runs no Worker",
                               "free_allowance": "100k Worker requests/day, 5 cron triggers, KV/D1/R2 quotas",
                               "benefit": "Failover copy of the edge gateway, or host keep-warm/cron Workers.",
                               "source": "live"})
        except Exception as exc:  # noqa: BLE001 - reported, never hidden
            limits.append(unknown_finding(policy, "cloudflare.cron_triggers_account", scope,
                                          f"script/schedule listing failed: {type(exc).__name__}: {exc}"))
        try:
            body = json.dumps({"query": CF_USAGE_QUERY, "variables": {
                "a": account_id, "s": day_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "e": day_end.strftime("%Y-%m-%dT%H:%M:%SZ"), "d": day_start.strftime("%Y-%m-%d")}}).encode()
            data = transport("POST", f"{CF_API}/graphql", headers, body) or {}
            if data.get("errors"):
                raise RuntimeError(str(data["errors"])[:200])
            accounts = ((data.get("data") or {}).get("viewer") or {}).get("accounts") or [{}]
            row = accounts[0]
            requests = sum((g.get("sum") or {}).get("requests", 0) for g in row.get("w") or [])
            kv_reads = kv_writes = 0
            for g in row.get("kv") or []:
                count = (g.get("sum") or {}).get("requests", 0)
                if (g.get("dimensions") or {}).get("actionType") == "read":
                    kv_reads += count
                else:
                    kv_writes += count
            day = day_start.strftime("%Y-%m-%d")
            limits.append(limit_finding(policy, "cloudflare.workers_requests_day", scope,
                                        requests, "live", f"UTC day {day}"))
            limits.append(limit_finding(policy, "cloudflare.kv_reads_day", scope, kv_reads, "live", f"UTC day {day}"))
            limits.append(limit_finding(policy, "cloudflare.kv_writes_day", scope, kv_writes, "live", f"UTC day {day}"))
        except Exception as exc:  # noqa: BLE001
            limits.append(unknown_finding(policy, "cloudflare.workers_requests_day", scope,
                                          f"GraphQL analytics failed: {type(exc).__name__}: {exc}"))
        try:
            projects = _cf_get(transport, headers, f"/accounts/{account_id}/pages/projects") or []
            builds = 0
            for proj in projects:
                for page in range(1, 21):
                    deps = _cf_get(transport, headers, f"/accounts/{account_id}/pages/projects/"
                                   f"{proj.get('name')}/deployments?page={page}&per_page=25") or []
                    recent = [d for d in deps if str(d.get("created_on", "")) >= month_start.isoformat()[:10]]
                    builds += len(recent)
                    if len(deps) < 25 or len(recent) < len(deps):
                        break
            if projects:
                limits.append(limit_finding(policy, "cloudflare.pages_builds_month", scope, builds, "live",
                                            f"{len(projects)} Pages project(s), deployments since {month_start:%Y-%m-%d}"))
        except Exception as exc:  # noqa: BLE001
            limits.append(unknown_finding(policy, "cloudflare.pages_builds_month", scope,
                                          f"Pages listing failed: {type(exc).__name__}: {exc}"))
    return limits, unused


# ── live: Render ─────────────────────────────────────────────────────────────


def _parse_ts(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def live_render(policy: dict, env: dict, transport: Transport, now: dt.datetime, root: Path) -> list[dict]:
    cfg = policy["render"]
    warm = keepwarm_hosts((root / cfg["keepwarm_worker"]).read_text(encoding="utf-8"))
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_hours = hours_in_month(now)
    workspaces: dict[str, dict] = {}
    errors = []
    # Keys are reported by position in policy render.api_key_envs ("key#1" = first entry),
    # never by env name or value (CodeQL py/clear-text-logging treats *api_key* data as secret).
    for position, key_env in enumerate(cfg["api_key_envs"], start=1):
        key = env.get(key_env)
        if not key:
            continue
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
        try:
            items = transport("GET", "https://api.render.com/v1/services?limit=100", headers, None) or []
        except Exception as exc:  # noqa: BLE001
            errors.append(f"key#{position}: {type(exc).__name__}")
            continue
        for item in items:
            svc = item.get("service", item)
            owner = str(svc.get("ownerId") or f"unknown-key#{position}")
            ws = workspaces.setdefault(owner, {"keys": set(), "services": {}, "headers": headers})
            ws["keys"].add(position)
            ws["services"][svc.get("id")] = svc
    findings = []
    for owner, ws in sorted(workspaces.items()):
        scope = f"render:{owner} ({'/'.join(f'key#{n}' for n in sorted(ws['keys']))})"
        free = [s for s in ws["services"].values()
                if (s.get("serviceDetails") or {}).get("plan") == "free" and s.get("suspended") != "suspended"]
        hot = [s for s in free if re.sub(r"^https://", "", (s.get("serviceDetails") or {}).get("url", "")) in warm]
        sleepy = [s.get("name", "?") for s in free if s not in hot]
        detail = (f"{len(hot)} free service(s) kept awake 24/7 by keep-warm "
                  f"({', '.join(s.get('name', '?') for s in hot) or 'none'}) x {month_hours}h.")
        if sleepy:
            detail += f" Also in this workspace (sleep when idle): {', '.join(sleepy)}."
        detail += " " + render_hours_note(len(hot), len(sleepy), month_hours, policy)
        findings.append(limit_finding(policy, "render.instance_hours_workspace_month", scope,
                                      len(hot) * month_hours, "live", detail,
                                      level=render_hours_level(len(hot), len(sleepy), policy)))
        minutes = 0.0
        try:
            for svc in free:
                deploys = transport("GET", f"https://api.render.com/v1/services/{svc.get('id')}/deploys?limit=100",
                                    ws["headers"], None) or []
                for item in deploys:
                    dep = item.get("deploy", item)
                    start, end = _parse_ts(dep.get("createdAt")), _parse_ts(dep.get("finishedAt"))
                    if start and end and start >= month_start:
                        minutes += (end - start).total_seconds() / 60.0
            findings.append(limit_finding(policy, "render.pipeline_minutes_month", scope, round(minutes, 1),
                                          "live", "Sum of deploy durations this month (upper bound of build minutes)."))
        except Exception as exc:  # noqa: BLE001
            findings.append(unknown_finding(policy, "render.pipeline_minutes_month", scope,
                                            f"deploy listing failed: {type(exc).__name__}"))
    if errors:
        findings.append(unknown_finding(policy, "render.instance_hours_workspace_month", "render:api",
                                        "service listing failed for " + ", ".join(errors)))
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
    url = next((env[n] for n in policy["supabase"]["db_url_envs"] if env.get(n)), None)
    if not url:
        return [unknown_finding(policy, "supabase.db_size_mb", "supabase", "DB_SCHEMA_CHECK_URL is not set")]
    if psql is _psql_scalar and not shutil.which("psql"):
        return [unknown_finding(policy, "supabase.db_size_mb", "supabase", "psql client is not installed")]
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
    """A measured live value replaces the static estimate for the same limit id."""
    measured = {f["id"] for f in live if f["level"] != "UNKNOWN"}
    kept = [f for f in static if f["id"] not in measured]
    rows = kept + live
    return sorted(rows, key=lambda f: (LEVEL_ORDER[f["level"]], f["id"], f["scope"]))


def build_report(policy: dict, root: Path, now: dt.datetime, live: bool, env: dict,
                 transport: Transport = default_transport) -> dict:
    files = tracked_files(root)
    static_limits = static_cron_findings(policy, root, files) + static_render_findings(policy, root, now)
    unused = scan_unused(policy, root, files)
    live_limits: list[dict] = []
    if live:
        cf_limits, cf_unused = live_cloudflare(policy, env, transport, now)
        live_limits += cf_limits + live_render(policy, env, transport, now, root) + live_supabase(policy, env)
        unused += cf_unused
    live_idle = {u["id"] for u in unused if u["id"].startswith("cloudflare.account.")}
    unused += [u for u in static_idle_accounts(policy, root, files) if u["id"] not in live_idle]
    return {"generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "mode": "live" if live else "static",
            "verified_on": policy["verified_on"], "thresholds": policy["thresholds"],
            "limits": merge_limits(static_limits, live_limits), "unused": unused,
            "blind_spots": policy.get("blind_spots", [])}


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
             "Render `key#N` = N-th entry of `render.api_key_envs` in config/free_tier_policy.json.", "",
             "### 1. Limits (crossed or approaching)", "",
             "| Level | Limit | Scope | Used / Limit | % | Source | Detail |", "|---|---|---|---|---|---|---|"]
    for f in report["limits"]:
        detail = (f["detail"] + (f" — if exceeded: {f['on_exceed']}" if f["level"] in ("WARN", "CRIT") else ""))
        lines.append(f"| {f['level']} | [{f['id']}]({f['reference']}) | {f['scope']} | "
                     f"{_fmt(f['used'])} / {_fmt(f['limit'])} {f['unit']} | {_fmt(f['pct'])} | "
                     f"{f['source']} | {detail.replace('|', '/')} |")
    lines += ["", "### 2. Unused free-tier benefits (planning)", "",
              "| Feature | Free allowance | Why it would help |", "|---|---|---|"]
    for u in report["unused"]:
        lines.append(f"| {u['title']} | {u['free_allowance']} | {u['benefit']} |")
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
        out.append(f"::warning title=Unused free-tier benefits ({len(report['unused'])})::{names}")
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
        lines.append(f"অব্যবহৃত free benefit: {len(report['unused'])}টি (বিস্তারিত workflow summary-তে)")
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
