#!/usr/bin/env python3
"""free_tier_watch.py — free-tier limits and repository-evidence report (#1506 follow-up).

বাংলা মন্তব্য: এই স্ক্রিপ্ট LIMIT ও FEATURE evidence আলাদা করে দেখায়:
  ১. LIMIT — সীমা পার বা কাছে এসেছে; unavailable/partial হলে UNKNOWN দেখায়।
  ২. FEATURE — source/config-এ text reference পাওয়া গেছে কি না; deployment বা live use নয়।
কোনো estimate-কে provider counter হিসেবে দেখায় না; source অনুযায়ী label দেয়।
(আগের `ops/ops/free-tier-health-check.sh` hardcoded নকল সংখ্যা দেখাত,
তাই এটি সেটির জায়গা নিয়েছে।)

Measurements and where each number comes from (``source`` column):

* ``static`` — repository declarations only: cron trigger upper bounds,
  keep-warm projections, and source-text feature candidates.
* ``estimate`` — derived from provider API listings, not a provider usage
  counter (currently Render always-on hours and deploy-duration minutes).
* ``live`` — provider-reported objects/counters or read-only database values
  (Cloudflare ops/schedules/analytics/Pages deployments and Supabase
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
    python ops/monitoring/free_tier_watch.py              # static only
    python ops/monitoring/free_tier_watch.py --live       # + provider APIs
    python ops/monitoring/free_tier_watch.py --live --json out.json \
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
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "ops" / "lib"))  # #2567: scripts/lib -> ops/lib (cloudflare_accounts lives here)
from cloudflare_accounts import load_config as load_cf_config  # noqa: E402
from cloudflare_accounts import placement_by_account, resolve_account  # noqa: E402
from free_tier_cloudflare import _cf_list_all, live_cloudflare as _live_cloudflare  # noqa: E402
from free_tier_render import _parse_ts, _render_list_page, live_render as _live_render  # noqa: E402

POLICY_PATH = ROOT / "config" / "free_tier_policy.json"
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


def live_cloudflare(policy: dict, env: dict, transport: Transport, now: dt.datetime) -> tuple[list[dict], list[dict]]:
    return _live_cloudflare(
        policy, env, transport, now, headers_for=cf_headers,
        limit_finding=limit_finding, unknown_finding=unknown_finding,
        unknown_findings=unknown_findings,
    )


# ── live: Render ─────────────────────────────────────────────────────────────


def live_render(policy: dict, env: dict, transport: Transport, now: dt.datetime, root: Path) -> list[dict]:
    return _live_render(
        policy, env, transport, now, root,
        keepwarm_hosts=keepwarm_hosts, hours_in_month=hours_in_month,
        render_hours_level=render_hours_level, render_hours_note=render_hours_note,
        level_for=level_for, limit_finding=limit_finding,
        unknown_finding=unknown_finding, unknown_findings=unknown_findings,
    )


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


# ── live: GitHub Actions minutes estimate (V.16b) ──────────────────────────


def _parse_github_ts(value: Any) -> dt.datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def live_github_actions(policy: dict, env: dict, transport: Transport, now: dt.datetime) -> list[dict]:
    """Estimate private-pool Actions minutes from completed-run durations (V.16b).

    Billing API 403s the workflow token (blind spot), so this sums
    created→updated durations of completed runs in the window. Public-repo
    runs cost nothing today — the number is the private-flip projection
    (V.17 gate input), labelled as estimate in every finding detail.
    """
    limit_id = "github.actions_minutes_est"
    cfg = policy.get("github") or {}
    repos = cfg.get("repos") or []
    if limit_id not in policy.get("limits", {}) or not repos:
        return []
    window_days = int(cfg.get("window_days", 30))
    pages = int(cfg.get("pages", 3))
    since = (now - dt.timedelta(days=window_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    token = (env.get("GITHUB_TOKEN") or env.get("GH_TOKEN") or "").strip()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "supremeai-free-tier-watch"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    findings: list[dict] = []
    for repo in repos:
        scope = f"github:{repo}"
        total_seconds = 0.0
        runs_seen = 0
        failure: str | None = None
        for page in range(1, pages + 1):
            url = (f"https://api.github.com/repos/{repo}/actions/runs"
                   f"?per_page=100&page={page}&created=%3E%3D{since}")
            try:
                body = transport("GET", url, headers, None) or {}
            except Exception as exc:  # noqa: BLE001 - collector failure → UNKNOWN row
                failure = f"{type(exc).__name__}: {exc}"
                break
            runs = body.get("workflow_runs") or []
            for run in runs:
                if run.get("status") != "completed":
                    continue
                created = _parse_github_ts(run.get("created_at"))
                updated = _parse_github_ts(run.get("updated_at"))
                if created and updated and updated >= created:
                    total_seconds += (updated - created).total_seconds()
                    runs_seen += 1
            if len(runs) < 100:
                break
        if failure:
            findings.append(unknown_finding(policy, limit_id, scope, failure))
            continue
        minutes = round(total_seconds / 60.0, 1)
        findings.append(limit_finding(
            policy, limit_id, scope, minutes, "live",
            detail=(f"Estimate: completed-run durations last {window_days}d ({runs_seen} runs, "
                    f"≤{pages} pages) projected onto the private minutes pool; public runs are free today."),
        ))
    return findings


# ── ledger: daily/monthly telemetry rows (V.16b) ────────────────────────────

LEDGER_DDL = (
    "CREATE TABLE IF NOT EXISTS free_tier_ledger ("
    "id bigserial PRIMARY KEY, recorded_at timestamptz NOT NULL, limit_id text NOT NULL, "
    "scope text NOT NULL, used double precision, limit_value double precision, "
    "pct double precision, level text NOT NULL, source text, detail text);"
)
# বাংলা মন্তব্য: ledger টেবিল আগে থেকে থাকলে nightly শুধু INSERT করে; DDL self-heal।


def _psql_exec(url: str, sql: str) -> None:
    # বাংলা মন্তব্য: psql list-argv কল — shell=False (owner-owned DB config)।
    out = subprocess.run(["psql", url, "-qAtqc", sql], capture_output=True, text=True, timeout=30)  # nosec B603 B607 - static list-argv psql call with internal config, shell=False
    if out.returncode != 0:
        raise RuntimeError((out.stderr or "psql failed").strip().splitlines()[-1][:160])


def _sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return repr(float(value))
    return "'" + str(value).replace("'", "''")[:2000] + "'"


PsqlExec = Callable[[str, str], None]


def write_ledger(report: dict, policy: dict, env: dict,
                 psql_exec: PsqlExec = _psql_exec) -> int:
    """Append one row per LIMIT finding to Supabase ``free_tier_ledger`` (V.16b).

    Returns rows written; raises RuntimeError when no DB URL (caller warns soft).
    """
    url = next((env[n] for n in policy["supabase"]["db_url_envs"] if env.get(n)), None)
    if not url:
        raise RuntimeError("no Supabase DB URL env configured")
    recorded_at = str(report.get("generated_at") or "")
    rows = []
    for finding in report["limits"]:
        rows.append("(" + ",".join([
            _sql_literal(recorded_at), _sql_literal(finding["id"]), _sql_literal(finding["scope"]),
            _sql_literal(finding.get("used")), _sql_literal(finding.get("limit")),
            _sql_literal(finding.get("pct")), _sql_literal(finding["level"]),
            _sql_literal(finding.get("source")), _sql_literal(finding.get("detail")),
        ]) + ")")
    if not rows:
        return 0
    psql_exec(url, LEDGER_DDL)
    psql_exec(url, "INSERT INTO free_tier_ledger "
                   "(recorded_at, limit_id, scope, used, limit_value, pct, level, source, detail) VALUES "
                   + ",".join(rows))
    return len(rows)


# ── critical issue upsert (V.16) ────────────────────────────────────────────

CRITICAL_MARKER = "<!-- free-tier-critical:v1 -->"


def upsert_critical_issue(report: dict, env: dict, transport: Transport = default_transport) -> str:
    """One rolling ``free-tier:critical`` issue for CRIT findings; auto-close when clear.

    Returns a short outcome string; raises on transport errors (caller warns soft).
    """
    token = (env.get("GITHUB_TOKEN") or env.get("GH_TOKEN") or "").strip()
    if not token:
        return "skipped:no-token"
    repo = (env.get("FREE_TIER_ISSUE_REPO") or env.get("GITHUB_REPOSITORY") or "Supremeai-bd/supremeai").strip()
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "supremeai-free-tier-watch",
    }
    crit = [f for f in report["limits"] if f["level"] == "CRIT"]
    search_url = (f"https://api.github.com/search/issues?q=repo:{repo}"
                  f"+free-tier-critical+in:body+state:open")
    found = transport("GET", search_url, headers, None) or {}
    items = found.get("items") or []
    existing = items[0] if items else None
    if not crit:
        if not existing:
            return "none"
        transport("PATCH", f"https://api.github.com/repos/{repo}/issues/{existing['number']}",
                  headers, json.dumps({
                      "state": "closed",
                      "body": (existing.get("body") or "")
                              + "\n\n_Cleared by free_tier_watch at " + str(report.get("generated_at")) + "._",
                  }).encode("utf-8"))
        return f"cleared:#{existing['number']}"
    ids = ", ".join(sorted({f['id'] for f in crit}))
    lines = [CRITICAL_MARKER, f"## Free-tier CRITICAL ({report.get('generated_at')})", "",
             "| Limit | Scope | Used | Limit | % |", "|---|---|---|---|---|"]
    for f in crit:
        lines.append(f"| {f['id']} | {f['scope']} | {_fmt(f.get('used'))} | {_fmt(f.get('limit'))} {f.get('unit','')} | {_fmt(f.get('pct'))} |")
    lines += ["", "Auto-managed by `ops/monitoring/free_tier_watch.py --open-critical-issue` (V.16). "
              "This issue auto-closes when no CRIT findings remain."]
    title = f"🚨 Free-tier CRITICAL: {ids}"[:160]
    body = "\n".join(lines)
    if existing:
        transport("PATCH", f"https://api.github.com/repos/{repo}/issues/{existing['number']}",
                  headers, json.dumps({"title": title, "body": body, "state": "open"}).encode("utf-8"))
        return f"updated:#{existing['number']}"
    payload: dict[str, Any] = {"title": title, "body": body, "labels": ["free-tier:critical"]}
    try:
        created = transport("POST", f"https://api.github.com/repos/{repo}/issues",
                            headers, json.dumps(payload).encode("utf-8")) or {}
    except Exception:  # label may not exist yet — create without it, body marker still tracks it
        payload.pop("labels", None)
        created = transport("POST", f"https://api.github.com/repos/{repo}/issues",
                            headers, json.dumps(payload).encode("utf-8")) or {}
    return f"created:#{created.get('number', '?')}"


# ── PR banner (V.16 non-blocking) ───────────────────────────────────────────


def banner_markdown(report: dict) -> str:
    """Short PR-summary banner: WARN/CRIT lines only; auto-clears when fixed."""
    flagged = [f for f in report["limits"] if f["level"] in ("WARN", "CRIT")]
    if not flagged:
        return "## Free-tier watch\n\n✅ No free-tier warnings (static scan).\n"
    lines = ["## ⚠️ Free-tier watch — non-blocking", "",
             "This banner is advisory (`continue-on-error`); it clears automatically once the readings drop below WARN.",
             "", "| Level | Limit | Scope | Used / Limit |", "|---|---|---|---|"]
    for f in flagged:
        lines.append(f"| {f['level']} | {f['id']} | {f['scope']} | {_fmt(f.get('used'))} / {_fmt(f.get('limit'))} {f.get('unit','')} ({_fmt(f.get('pct'))}%) |")
    return "\n".join(lines) + "\n"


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
        live_limits += (cf_limits + live_render(policy, env, transport, now, root)
                      + live_supabase(policy, env) + live_github_actions(policy, env, transport, now))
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
    parser.add_argument("--ledger", action="store_true", help="append findings to Supabase free_tier_ledger (V.16b)")
    parser.add_argument("--open-critical-issue", action="store_true", help="upsert the rolling free-tier:critical issue (V.16)")
    parser.add_argument("--banner", action="store_true", help="PR banner mode: WARN/CRIT annotations + short summary section (V.16)")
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
        if args.banner:
            flagged = [f for f in report["limits"] if f["level"] in ("WARN", "CRIT")]
            for finding in flagged:
                print(f"::warning title=free-tier {finding['level']}::{finding['id']} ({finding['scope']}) "
                      f"{_fmt(finding.get('used'))}/{_fmt(finding.get('limit'))} {finding.get('unit', '')}")
            if args.summary:
                with open(args.summary, "a", encoding="utf-8") as fh:
                    fh.write("\n" + banner_markdown(report))
        if args.ledger:
            try:
                written = write_ledger(report, load_policy(), env)
                print(f"ledger: wrote {written} row(s) to free_tier_ledger")
            except Exception as exc:  # noqa: BLE001 - telemetry must never break the watch
                print(f"::warning title=free-tier ledger::write failed: {type(exc).__name__}: {exc}")
        if args.open_critical_issue:
            try:
                print(f"critical-issue: {upsert_critical_issue(report, env)}")
            except Exception as exc:  # noqa: BLE001 - same soft-fail contract
                print(f"::warning title=free-tier critical issue::upsert failed: {type(exc).__name__}: {exc}")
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
