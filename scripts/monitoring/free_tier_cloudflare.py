"""Cloudflare collectors used by ``free_tier_watch``.

Kept separate from the CLI/report module so provider pagination and partial-data
handling stay testable without growing the monitor entrypoint into a monolith.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import urllib.parse
from typing import Any, Callable

Transport = Callable[[str, str, dict, bytes | None], Any]

CF_API = "https://api.cloudflare.com/client/v4"
CF_USAGE_QUERY = """query($a: String!, $s: Time!, $e: Time!, $d: Date!) {
  viewer { accounts(filter: {accountTag: $a}) {
    w: workersInvocationsAdaptive(limit: 10000, filter: {datetime_geq: $s, datetime_lt: $e}) { sum { requests } }
    kv: kvOperationsAdaptiveGroups(limit: 100, filter: {date: $d}) { sum { requests } dimensions { actionType } }
  } }
}"""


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


def _script_rows(policy: dict, scope: str, account_id: str, headers: dict,
                 transport: Transport, limit_finding: Callable, unknown_finding: Callable,
                 unknown_findings: Callable) -> tuple[list[dict], list[dict]]:
    script_ids = ("cloudflare.workers_per_account", "cloudflare.cron_triggers_account")
    unused: list[dict] = []
    try:
        scripts, complete = _cf_list_all(transport, headers, f"/accounts/{account_id}/workers/scripts")
        listed_names = [item.get("id") for item in scripts
                        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]]
        names = list(dict.fromkeys(listed_names))
        complete = complete and len(names) == len(scripts)
    except Exception as exc:  # noqa: BLE001
        reason = f"script listing failed: {type(exc).__name__}"
        return unknown_findings(policy, script_ids, scope, reason), unused

    source = "live" if complete else "lower_bound"
    detail = ", ".join(names) or "no scripts returned"
    if not complete:
        detail += "; script inventory reached a page cap or contained malformed rows"
    limits = [limit_finding(policy, "cloudflare.workers_per_account", scope, len(names), source, detail)]

    cron_names: list[str] = []
    schedule_error = None
    for name in names:
        try:
            encoded_name = urllib.parse.quote(name, safe="")
            schedules = _cf_get(
                transport, headers,
                f"/accounts/{account_id}/workers/scripts/{encoded_name}/schedules",
            ) or {}
            rows = schedules.get("schedules")
            if not isinstance(rows, list):
                raise RuntimeError("schedule result was not a list")
            for row in rows:
                if not isinstance(row, dict) or not row.get("cron"):
                    raise RuntimeError("schedule row missing cron expression")
                cron_names.append(f"{name} ({row['cron']})")
        except Exception as exc:  # noqa: BLE001
            schedule_error = f"schedule listing failed for a script: {type(exc).__name__}"
            break

    if schedule_error:
        limits.append(unknown_finding(policy, "cloudflare.cron_triggers_account", scope, schedule_error))
    else:
        cron_detail = ", ".join(cron_names) or "no cron triggers returned"
        if not complete:
            cron_detail += "; script inventory is incomplete"
        limits.append(limit_finding(
            policy, "cloudflare.cron_triggers_account", scope, len(cron_names), source, cron_detail,
        ))
    if complete and not names:
        unused.append({
            "axis": "UNUSED",
            "id": f"cloudflare.account.{scope.removeprefix('cloudflare:')}",
            "title": f"No Worker scripts visible in Cloudflare account '{scope.removeprefix('cloudflare:')}'",
            "free_allowance": "100k Worker requests/day, 5 cron triggers, KV/D1/R2 quotas",
            "benefit": "Potential failover copy of the edge gateway, or host keep-warm/cron Workers.",
            "source": "live",
            "detail": "No scripts were returned to this credential; live entitlement and account-wide visibility were not verified.",
        })
    return limits, unused


def _worker_usage(policy: dict, scope: str, rows: Any, day: str,
                  limit_finding: Callable, unknown_finding: Callable) -> dict:
    limit_id = "cloudflare.workers_requests_day"
    if not isinstance(rows, list):
        return unknown_finding(policy, limit_id, scope, "GraphQL response omitted Worker invocation rows")
    requests = 0
    for row in rows:
        count = ((row.get("sum") or {}).get("requests") if isinstance(row, dict) else None)
        if not isinstance(count, (int, float)):
            return unknown_finding(policy, limit_id, scope, "Worker analytics contained a malformed invocation row")
        requests += count
    capped = len(rows) >= 10000
    source = "lower_bound" if capped else "live"
    detail = f"Previous completed UTC day: {day}; Worker invocation rows={len(rows)}."
    if capped:
        detail += " Query row limit reached; count may be incomplete."
    return limit_finding(policy, limit_id, scope, requests, source, detail)


def _kv_usage(policy: dict, scope: str, rows: Any,
              limit_finding: Callable, unknown_findings: Callable) -> list[dict]:
    ids = ("cloudflare.kv_reads_day", "cloudflare.kv_writes_day")
    if not isinstance(rows, list):
        return unknown_findings(policy, ids, scope, "GraphQL response omitted KV operation rows")
    reads = writes = 0
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("dimensions") or {}, dict):
            return unknown_findings(policy, ids, scope, "KV analytics contained a malformed row")
        action = (row.get("dimensions") or {}).get("actionType")
        count = (row.get("sum") or {}).get("requests")
        if not isinstance(count, (int, float)):
            return unknown_findings(policy, ids, scope, "KV analytics contained a malformed count")
        if action == "read":
            reads += count
        elif action in {"write", "delete", "list"}:
            writes += count
        else:
            return unknown_findings(policy, ids, scope, "KV analytics contained an unrecognized action")
    capped = len(rows) >= 100
    source = "lower_bound" if capped else "live"
    detail = f"KV analytics result rows={len(rows)}."
    if capped:
        detail += " Query row limit reached; counts may be incomplete."
    return [
        limit_finding(policy, ids[0], scope, reads, source, detail),
        limit_finding(policy, ids[1], scope, writes, source, detail),
    ]


def _analytics_rows(policy: dict, scope: str, account_id: str, headers: dict,
                    transport: Transport, day_start: dt.datetime, day_end: dt.datetime,
                    limit_finding: Callable, unknown_finding: Callable,
                    unknown_findings: Callable) -> list[dict]:
    ids = ("cloudflare.workers_requests_day", "cloudflare.kv_reads_day", "cloudflare.kv_writes_day")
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
    except Exception as exc:  # noqa: BLE001
        return unknown_findings(policy, ids, scope, f"GraphQL analytics failed: {type(exc).__name__}")
    row = accounts[0]
    worker = _worker_usage(policy, scope, row.get("w"), day_start.strftime("%Y-%m-%d"),
                           limit_finding, unknown_finding)
    kv = _kv_usage(policy, scope, row.get("kv"), limit_finding, unknown_findings)
    return [worker, *kv]


def _created_on(value: Any) -> dt.datetime | None:
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=dt.timezone.utc) if parsed.tzinfo is None else parsed


def _pages_rows(policy: dict, scope: str, account_id: str, headers: dict,
                transport: Transport, month_start: dt.datetime,
                limit_finding: Callable, unknown_finding: Callable) -> dict:
    limit_id = "cloudflare.pages_builds_month"
    try:
        projects, projects_complete = _cf_list_all(
            transport, headers, f"/accounts/{account_id}/pages/projects")
        builds = 0
        truncated = not projects_complete
        for project in projects:
            if not isinstance(project, dict) or not project.get("name"):
                truncated = True
                continue
            name = urllib.parse.quote(str(project["name"]), safe="")
            for page in range(1, 21):
                deployments = _cf_get(
                    transport, headers,
                    f"/accounts/{account_id}/pages/projects/{name}/deployments?page={page}&per_page=25",
                )
                if not isinstance(deployments, list):
                    raise RuntimeError("Pages deployments result was not a list")
                for deployment in deployments:
                    created = (_created_on(deployment.get("created_on"))
                               if isinstance(deployment, dict) else None)
                    if created is None:
                        truncated = True
                    elif created >= month_start:
                        builds += 1
                if len(deployments) < 25:
                    break
                if page == 20:
                    truncated = True
        source = "lower_bound" if truncated else "live"
        detail = (f"{len(projects)} Pages project(s), deployments since {month_start:%Y-%m-%d}. "
                  f"{'At least ' if truncated else ''}{builds} deployment(s).")
        if truncated:
            detail += " One or more project lists hit a page cap or returned malformed inventory."
        return limit_finding(policy, limit_id, scope, builds, source, detail)
    except Exception as exc:  # noqa: BLE001
        return unknown_finding(policy, limit_id, scope, f"Pages listing failed: {type(exc).__name__}")


def live_cloudflare(policy: dict, env: dict, transport: Transport, now: dt.datetime,
                    *, headers_for: Callable, limit_finding: Callable,
                    unknown_finding: Callable, unknown_findings: Callable) -> tuple[list[dict], list[dict]]:
    limits: list[dict] = []
    unused: list[dict] = []
    day_end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_start = day_end - dt.timedelta(days=1)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    script_ids = ("cloudflare.workers_per_account", "cloudflare.cron_triggers_account")
    analytics_ids = ("cloudflare.workers_requests_day", "cloudflare.kv_reads_day", "cloudflare.kv_writes_day")
    for account in policy["cloudflare"]["accounts"]:
        scope = f"cloudflare:{account['label']}"
        account_id = env.get(account["account_id_env"])
        headers = headers_for(policy, account["label"], env)
        if not account_id or not headers:
            ids = script_ids + analytics_ids + ("cloudflare.pages_builds_month",)
            limits.extend(unknown_findings(policy, ids, scope,
                                           f"{account['account_id_env']} or its credential is not set"))
            continue
        script_rows, account_unused = _script_rows(
            policy, scope, account_id, headers, transport, limit_finding,
            unknown_finding, unknown_findings,
        )
        limits.extend(script_rows)
        unused.extend(account_unused)
        limits.extend(_analytics_rows(
            policy, scope, account_id, headers, transport, day_start, day_end,
            limit_finding, unknown_finding, unknown_findings,
        ))
        limits.append(_pages_rows(
            policy, scope, account_id, headers, transport, month_start,
            limit_finding, unknown_finding,
        ))
    return limits, unused
