#!/usr/bin/env python3
"""Smoke-check the exact Render service selected by CI, without release credentials.

CI sets RENDER_CANARY_URL to the provider-resolved URL and RENDER_SERVICE_NAME
to the matrix role. Standalone usage also accepts:
  RENDER_CANARY_URLS_JSON='[{"name":"primary","url":"https://.../health/live"}]'
  (Also tolerates PowerShell-stripped unquoted object syntax such as
   '[{name:primary,url:https://.../health/live}]'.)

An empty value is a hard failure. This prevents an old hard-coded list of
non-existent services from masking which production services are authoritative.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

# ── Task 9 Phase 4 (issue #1872) ────────────────────────────────────────────
# প্রসারিত প্রোব: শুধু /health নয় — লগইন surface (captcha-config), guest SSE
# চ্যাট ও MCP Tower surface। নতুন auto-rollback নেই (#1468 opt-in নকশা অক্ষত)।
# cold-start (~১ মিনিট free-tier): 502/503/504-এ ধৈর্য্যশীল রি-ট্রাই উইন্ডো।
EXTRA_PROBES: dict[str, tuple[str, str]] = {
    # name: (method, path) — target base URL-এর সাথে যুক্ত হয়
    "captcha-config": ("GET", "/api/auth/captcha-config"),
    "guest-sse": ("POST", "/api/v1/stream/chat"),
    "mcp-tower": ("GET", "/api/mcp-tower/health"),
}
# লাইভ রুট যাচাই: অথেন্টিকেশন-গেটেড 4xx = সারফেস জীবিত; 5xx = অসুস্থ।
COLD_START_ATTEMPTS = 6
COLD_START_SLEEP_S = 15
COLD_START_CODES = {502, 503, 504}


def extra_probe_urls(base_url: str, probe_names: list[str]) -> list[tuple[str, str, str]]:
    """(name, method, url) তৈরি করে — অজ্ঞাত প্রোব-নাম = ValueError (fail-closed)।"""
    out: list[tuple[str, str, str]] = []
    for name in probe_names:
        key = name.strip()
        if key not in EXTRA_PROBES:
            raise ValueError(f"unknown probe {key!r}; known: {sorted(EXTRA_PROBES)}")
        method, path = EXTRA_PROBES[key]
        out.append((key, method, base_url.rstrip("/") + path))
    return out


def send_telegram_alert(message: str) -> bool:
    """ক্যানারি ব্যর্থতার সংক্ষিপ্ত সতর্কতা (env-ঐচ্ছিক; না থাকলে নীরবে skip)।
    বার্তায় response body/exception text নয় — শুধু সার্ভিস-নাম ও ত্রুটি-শ্রেণি (CWE-209)।"""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False
    payload = json.dumps({"chat_id": chat_id, "text": message[:3500]}).encode("utf-8")
    req = urllib.request.Request(  # nosec B310 - fixed Telegram https endpoint
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "SupremeAI-Canary/2.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # nosec B310
            return resp.status == 200
    except Exception as exc:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)
        return False


def parse_canary_targets(raw: str) -> list[dict[str, Any]]:
    """Parse RENDER_CANARY_URLS_JSON, tolerating unquoted keys/values when set via CLI."""
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return parsed
    except json.JSONDecodeError as exc:
        import logging
        logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)

    # Fallback: parse `{name:...,url:...}` items stripped of quotes by PowerShell/CLI
    targets: list[dict[str, Any]] = []
    for obj_match in re.finditer(r"\{([^{}]+)\}", raw):
        body = obj_match.group(1)
        item: dict[str, Any] = {}
        for pair in body.split(","):
            if ":" not in pair:
                continue
            k, v = pair.split(":", 1)
            key = k.strip().strip('"').strip("'")
            val = v.strip().strip('"').strip("'")
            if key:
                if val.lower() == "false":
                    item[key] = False
                elif val.lower() == "true":
                    item[key] = True
                else:
                    item[key] = val
        if "url" in item:
            targets.append(item)
    if targets:
        return targets
    raise ValueError(f"Unable to parse RENDER_CANARY_URLS_JSON: {raw!r}")


def main() -> int:
    if url := os.environ.get("RENDER_CANARY_URL", "").strip():
        # CI is strict for every runtime service (including MCP); a redirect
        # cannot prove the health of the URL bound to the selected service.
        return check_targets([{"name": os.environ.get("RENDER_SERVICE_NAME", "render"), "url": url}], strict=True)
    raw = os.environ.get("RENDER_CANARY_URLS_JSON", "").strip()
    if not raw:
        print("RENDER_CANARY_URLS_JSON is not configured; refusing an unverified canary.", file=sys.stderr)
        return 1
    try:
        targets = parse_canary_targets(raw)
    except ValueError as exc:
        print(f"Invalid RENDER_CANARY_URLS_JSON: {exc}", file=sys.stderr)
        return 1
    if not isinstance(targets, list) or not targets:
        print("RENDER_CANARY_URLS_JSON must be a non-empty list.", file=sys.stderr)
        return 1

    return check_targets(targets)


def _probe_once(
    method: str, url: str, timeout: int = 45, strict_url: str | None = None
) -> tuple[bool, str, bool]:
    """একটি HTTP প্রোব। ফেরত: (ok, error_class, is_suspended)।
    অথেন্টিকেশন-গেটেড 4xx = সারফেস জীবিত (ok=True) — শুধু 5xx/নেটওয়ার্ক = অসুস্থ।
    (guest-sse POST-এর মতো প্রোবে 401/422/429 = লাইভ।)
    strict_url দিলে রিডাইরেক্ট = ব্যর্থ (CI: রিডাইরেক্ট নির্বাচিত সার্ভিসের
    স্বাস্থ্য প্রমাণ করতে পারে না)।"""
    try:
        body = None
        if method == "POST":
            body = json.dumps({"messages": [{"role": "user", "content": "canary"}]}).encode("utf-8")
        request = urllib.request.Request(  # nosec B310 - env/config-owned https URL
            url,
            data=body,
            headers={
                "User-Agent": "SupremeAI-Canary/2.0",
                "Content-Type": "application/json",
            },
            method=method,
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
            if strict_url and response.geturl() != strict_url:
                return False, "redirected", False
            if 200 <= response.status < 500:
                return True, "", False
            return False, f"HTTP {response.status}", False
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(512).decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            import logging
            logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)
        headers = getattr(exc, "headers", None)
        routing = headers.get("x-render-routing", "") if headers else ""
        if routing == "suspend-by-user" or "suspended by its owner" in body.lower():
            return False, f"HTTP {exc.code}: Service suspended by owner on Render", True
        if exc.code < 500:
            return True, "", False
        return False, f"HTTP {exc.code}", False
    except (OSError, urllib.error.URLError, RuntimeError) as exc:
        # ত্রুটি-শ্রেণি শুধু (body echo নয়) — CWE-209
        return False, type(exc).__name__, False


def check_targets(targets: list[dict[str, Any]], *, strict: bool = False) -> int:
    failed: list[str] = []
    for target in targets:
        name = str(target.get("name", "unnamed"))
        url = str(target.get("url", ""))
        if not url.startswith("https://"):
            failed.append(f"{name}: invalid URL")
            continue
        is_auxiliary = not strict and (
            name in ("ci-runner", "supremeai-ci-runner", "mcp-tower", "supremeai-mcp-tower")
            or target.get("critical") in (False, "false", "False", "0")
        )

        # ── মূল health URL + প্রসারিত প্রোব (Phase 4) ────────────────────────
        probe_list: list[tuple[str, str, str]] = [("health", "GET", url)]
        raw_probes = target.get("probes") or os.environ.get("RENDER_CANARY_EXTRA_PROBES", "")
        if isinstance(raw_probes, str):
            probe_names = [p for p in raw_probes.split(",") if p.strip()]
        else:
            probe_names = [str(p) for p in raw_probes]
        try:
            probe_list.extend(extra_probe_urls(url, probe_names))
        except ValueError as exc:
            failed.append(f"{name}: {exc}")
            continue

        for probe_name, method, probe_url in probe_list:
            ok = False
            is_suspended = False
            last_error = "unknown error"
            max_attempts = COLD_START_ATTEMPTS if not is_auxiliary else 5
            for attempt in range(1, max_attempts + 1):
                strict_url = probe_url if (strict and probe_name == "health") else None
                probe_ok, err_class, suspended = _probe_once(
                    method, probe_url, strict_url=strict_url
                )
                if probe_ok:
                    print(f"OK {name}/{probe_name}: {probe_url}")
                    ok = True
                    break
                last_error = err_class
                if suspended:
                    is_suspended = True
                    break
                # cold-start (~১ মিনিট free-tier): 5xx-এ ধৈর্য্যশীল উইন্ডো
                if attempt < max_attempts:
                    time.sleep(COLD_START_SLEEP_S)
            if not ok:
                if is_auxiliary:
                    reason = "Service Suspended by Owner" if is_suspended else "Auxiliary/Batch Runner Degraded"
                    print(
                        f"WARN [{reason}] {name}/{probe_name}: {last_error} (non-blocking for user-facing production traffic)",
                        file=sys.stderr,
                    )
                else:
                    failed.append(f"{name}/{probe_name}: {last_error}")

    if failed:
        print("Render canary failed:", *failed, sep="\n- ", file=sys.stderr)
        # Phase 4: Telegram alert (env-ঐচ্ছিক) — নতুন auto-rollback নয়।
        alert_lines = "\n".join(f"- {item}" for item in failed[:10])
        sent = send_telegram_alert(f"🚨 Render canary FAILED\n{alert_lines}")
        if sent:
            print("Telegram alert sent.")
        else:
            print("Telegram alert not sent (env unset or send failed) — log-only.", file=sys.stderr)
        return 1
    print("Render canary passed for all configured authoritative targets.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
