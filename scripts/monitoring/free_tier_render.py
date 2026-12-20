"""Render inventory and deploy-duration estimators for ``free_tier_watch``.

The Render REST payloads provide service/deploy listings here, not authoritative
workspace quota counters. Full pages are therefore marked incomplete rather than
continued with a guessed cursor.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.parse
from pathlib import Path
from typing import Any, Callable

Transport = Callable[[str, str, dict, bytes | None], Any]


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
    """Read one bounded page without guessing the API's continuation cursor."""
    url = f"https://api.render.com/v1{path}?{urllib.parse.urlencode({'limit': page_size})}"
    page = transport("GET", url, headers, None)
    if page is None:
        page = []
    if not isinstance(page, list):
        raise RuntimeError("Render list endpoint returned a non-list payload")
    return page, len(page) < page_size


def _collect_services(cfg: dict, env: dict, transport: Transport) -> tuple[dict, list, list, list, set]:
    workspaces: dict[str, dict] = {}
    missing_keys: list[tuple[int, str]] = []
    failed_keys: list[tuple[int, str]] = []
    empty_keys: list[int] = []
    incomplete_keys: set[int] = set()
    for position, key_env in enumerate(cfg["api_key_envs"], start=1):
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
            service = item.get("service", item) if isinstance(item, dict) else None
            if not isinstance(service, dict) or not service.get("id"):
                incomplete_keys.add(position)
                continue
            owner = str(service.get("ownerId") or f"unknown-key#{position}")
            workspace = workspaces.setdefault(
                owner, {"keys": set(), "services": {}, "headers": headers},
            )
            workspace["keys"].add(position)
            workspace["services"][service["id"]] = service
    return workspaces, missing_keys, failed_keys, empty_keys, incomplete_keys


def _hours_row(policy: dict, owner: str, workspace: dict, month_hours: int, warm: set[str],
               incomplete_keys: set[int], render_hours_level: Callable,
               render_hours_note: Callable, limit_finding: Callable) -> tuple[dict, set[int], list[dict], bool]:
    keys = sorted(workspace["keys"])
    scope = f"render:{owner} ({'/'.join(f'key#{n}' for n in keys)})"
    scope_key = f"render:workspace:{owner}"
    covers_scopes = tuple(f"render:key#{position}" for position in keys)
    service_rows = list(workspace["services"].values())
    unclassified = [
        service for service in service_rows
        if not isinstance(service.get("serviceDetails"), dict)
        or not service["serviceDetails"].get("plan")
        or (service["serviceDetails"].get("plan") == "free"
            and not service["serviceDetails"].get("url"))
    ]
    free = [service for service in service_rows
            if (service.get("serviceDetails") or {}).get("plan") == "free"
            and service.get("suspended") != "suspended"]
    hot = [service for service in free
           if re.sub(r"^https://", "", (service.get("serviceDetails") or {}).get("url", "")) in warm]
    sleepy = [service.get("name", "?") for service in free if service not in hot]
    incomplete = bool(set(keys) & incomplete_keys) or bool(unclassified)
    detail = (f"Estimate: {len(hot)} listed free service(s) matched to keep-warm "
              f"({', '.join(service.get('name', '?') for service in hot) or 'none'}) x {month_hours}h; "
              "instance-hour usage is not provider-reported.")
    if sleepy:
        detail += f" Also listed in this workspace (sleep when idle; actual hours unknown): {', '.join(sleepy)}."
    level = render_hours_level(len(hot), len(sleepy), policy)
    if incomplete:
        detail += " Known listed rows: " + render_hours_note(len(hot), len(sleepy), month_hours, policy)
        detail += " Service inventory hit the 100-item page cap, had unclassified rows, or contained malformed rows; projection may omit services."
        if level == "OK":
            level = "UNKNOWN"
    else:
        detail += " " + render_hours_note(len(hot), len(sleepy), month_hours, policy)
    row = limit_finding(
        policy, "render.instance_hours_workspace_month", scope, len(hot) * month_hours,
        "lower_bound" if incomplete else "estimate", detail, level=level,
        scope_key=scope_key, covers_scopes=covers_scopes,
    )
    return row, set(keys), free, incomplete


def _pipeline_row(policy: dict, owner: str, workspace: dict, free: list[dict],
                  inventory_incomplete: bool, month_start: dt.datetime, transport: Transport,
                  limit_finding: Callable, unknown_finding: Callable,
                  level_for: Callable) -> dict:
    keys = sorted(workspace["keys"])
    scope = f"render:{owner} ({'/'.join(f'key#{n}' for n in keys)})"
    scope_key = f"render:workspace:{owner}"
    covers_scopes = tuple(f"render:key#{position}" for position in keys)
    minutes = 0.0
    complete = not inventory_incomplete
    notes = ["service inventory is incomplete"] if inventory_incomplete else []
    try:
        for service in free:
            service_id = urllib.parse.quote(str(service["id"]), safe="")
            deploys, page_complete = _render_list_page(
                transport, f"/services/{service_id}/deploys", workspace["headers"],
            )
            if not page_complete:
                complete = False
                notes.append("deploy list reached the 100-item page cap")
            for item in deploys:
                deploy = item.get("deploy", item) if isinstance(item, dict) else None
                if not isinstance(deploy, dict):
                    complete = False
                    notes.append("malformed deploy row")
                    continue
                started = _parse_ts(deploy.get("createdAt"))
                finished = _parse_ts(deploy.get("finishedAt"))
                if started is None:
                    complete = False
                    notes.append("deploy row has no parseable createdAt")
                    continue
                if started >= month_start:
                    if finished is None or finished < started:
                        complete = False
                        notes.append("current-month deploy has no valid finishedAt")
                        continue
                    minutes += (finished - started).total_seconds() / 60.0
        limit = policy["limits"]["render.pipeline_minutes_month"]["limit"]
        level = level_for(round(minutes * 100.0 / limit, 1), policy["thresholds"])
        if not complete and level == "OK":
            level = "UNKNOWN"
        detail = ("Approximate sum of listed createdAt-to-finishedAt deploy durations; "
                  "not a Render-reported build-minute counter.")
        if not complete:
            detail += " Incomplete listing/rows: " + "; ".join(sorted(set(notes))) + "."
        return limit_finding(
            policy, "render.pipeline_minutes_month", scope, round(minutes, 1), "estimate",
            detail, level=level, scope_key=scope_key, covers_scopes=covers_scopes,
        )
    except Exception as exc:  # noqa: BLE001
        return unknown_finding(
            policy, "render.pipeline_minutes_month", scope,
            f"deploy listing failed: {type(exc).__name__}", scope_key=scope_key,
        )


def live_render(policy: dict, env: dict, transport: Transport, now: dt.datetime, root: Path,
                *, keepwarm_hosts: Callable, hours_in_month: Callable,
                render_hours_level: Callable, render_hours_note: Callable,
                level_for: Callable, limit_finding: Callable,
                unknown_finding: Callable, unknown_findings: Callable) -> list[dict]:
    cfg = policy["render"]
    warm = keepwarm_hosts((root / cfg["keepwarm_worker"]).read_text(encoding="utf-8"))
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_hours = hours_in_month(now)
    workspaces, missing, failed, empty, incomplete = _collect_services(cfg, env, transport)
    findings: list[dict] = []
    represented: set[int] = set()
    for owner, workspace in sorted(workspaces.items()):
        hours, keys, free, inventory_incomplete = _hours_row(
            policy, owner, workspace, month_hours, warm, incomplete,
            render_hours_level, render_hours_note, limit_finding,
        )
        represented.update(keys)
        findings.append(hours)
        findings.append(_pipeline_row(
            policy, owner, workspace, free, inventory_incomplete, month_start, transport,
            limit_finding, unknown_finding, level_for,
        ))
    for position in empty:
        scope = f"render:key#{position}"
        findings.append(limit_finding(
            policy, "render.instance_hours_workspace_month", scope, 0, "estimate",
            "Render service listing returned no services for this key; this is not a provider usage counter.",
            scope_key=scope,
        ))
        findings.append(limit_finding(
            policy, "render.pipeline_minutes_month", scope, 0, "estimate",
            "No services were listed for this key; no deploy-duration estimate is available.",
            scope_key=scope,
        ))
    for position, reason in [*missing, *failed]:
        scope = f"render:key#{position}"
        findings.extend(unknown_finding(policy, limit_id, scope, reason, scope_key=scope)
                        for limit_id in ("render.instance_hours_workspace_month", "render.pipeline_minutes_month"))
    for position in sorted(incomplete - represented):
        scope = f"render:key#{position}"
        reason = "Service listing was incomplete and returned no usable workspace identity."
        findings.extend(unknown_finding(policy, limit_id, scope, reason, scope_key=scope)
                        for limit_id in ("render.instance_hours_workspace_month", "render.pipeline_minutes_month"))
    if not cfg["api_key_envs"]:
        findings.extend(unknown_findings(
            policy, ("render.instance_hours_workspace_month", "render.pipeline_minutes_month"),
            "render:api", "no Render API key env vars are configured in policy",
        ))
    return findings
