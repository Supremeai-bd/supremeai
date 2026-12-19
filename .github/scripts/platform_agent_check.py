#!/usr/bin/env python3
"""platform-agent (agent-11) scheduled sweep — daily (ops-maintenance.yml UTC `0 21 * * 0-5` / BDT Sunday `0 21 * * 6`).

Rules: AGENTS.md — the Single Door SSOT (`রোল: watcher`; #2841, #1526).
Probes every connected 3rd-party platform with its REAL API keys (pulled from
Infisical at runtime via universal auth), writes a markdown report to
$GITHUB_STEP_SUMMARY, and opens/updates a deduped GitHub issue labelled
`handoff:platform` when anything is DOWN/degraded.

stdlib-only (no pip install) — keep it that way for fast, dependency-free CI.

Exit codes: 0 = all checks OK (skips allowed), 1 = at least one FAILED.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

INFISICAL_HOST = os.environ.get("INFISICAL_HOST", "https://app.infisical.com")
REPO = os.environ.get("GITHUB_REPOSITORY", "Supremeai-bd/supremeai")
ISSUE_TITLE_PREFIX = "[platform-agent]"
ISSUE_LABEL = "handoff:platform"
HTTP_TIMEOUT = 12

results: list[dict] = []


def record(platform: str, check: str, ok: bool | None, detail: str, critical: bool = False, alert: bool = False) -> None:
    """ok=True PASS, ok=False FAIL, ok=None SKIP; alert=True → WARN-ব্যান্ড upsert-র অ্যালার্ট সেকশনে যাবে (#2625)."""
    results.append(
        {"platform": platform, "check": check, "ok": ok, "detail": detail, "critical": critical, "alert": alert}
    )


def http(method: str, url: str, *, headers: dict | None = None, body: bytes | None = None, timeout: int = HTTP_TIMEOUT):
    req = urllib.request.Request(url, data=body, method=method)
    # #2625: ডিফল্ট UA — CF-1010 জাতীয় WAF বট-ব্লক Python-urllib-কে টার্গেট করে;
    # বর্ণনামূলক UA দিলে কিছু WAF প্রোডিক্ট-কে রেকগনাইজ করে (লাইভ প্রমাণ: এই UA-সহ প্রোব
    # mistral/kaggle 200 পায়; caller-override এখনো সম্ভব)।
    req.add_header("User-Agent", "SupremeAI-PlatformSweep/2.0 (+https://github.com/Supremeai-bd/supremeai; agent-11)")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.status, res.read().decode("utf-8", "replace"), dict(res.headers)
    except urllib.error.HTTPError as err:  # non-2xx
        return err.code, err.read().decode("utf-8", "replace")[:500], dict(err.headers)
    except Exception as err:  # network/timeout/DNS
        return 0, f"{type(err).__name__}: {err}", {}


def json_body(payload) -> bytes:
    return json.dumps(payload).encode()


# ── Infisical ────────────────────────────────────────────────────────────────

def infisical_login() -> str | None:
    client_id = os.environ.get("INFISICAL_CLIENT_ID", "")
    client_secret = os.environ.get("INFISICAL_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        record("infisical", "universal-auth login", None, "INFISICAL_CLIENT_ID/SECRET not set — vault probes will be skipped")
        return None
    status, body, _ = http(
        "POST",
        f"{INFISICAL_HOST}/api/v1/auth/universal-auth/login",
        headers={"Content-Type": "application/json"},
        body=json_body({"clientId": client_id, "clientSecret": client_secret}),
    )
    if status == 200:
        token = json.loads(body).get("accessToken")
        record("infisical", "universal-auth login", True, "HTTP 200")
        return token
    record("infisical", "universal-auth login", False, f"HTTP {status}: {body[:180]}", critical=True)
    return None


def infisical_secrets(token: str | None) -> dict:
    """All prod secrets as a case-insensitive dict (import-aware v3 raw)."""
    if not token:
        return {}
    project_id = os.environ.get("INFISICAL_PROJECT_ID", "")
    if not project_id:
        record("infisical", "secrets pull", None, "INFISICAL_PROJECT_ID not set")
        return {}
    query = urllib.parse.urlencode(
        {"workspaceId": project_id, "environment": "prod", "includeImports": "true", "recursive": "true"}
    )
    status, body, _ = http(
        "GET", f"{INFISICAL_HOST}/api/v3/secrets/raw?{query}", headers={"Authorization": f"Bearer {token}"}
    )
    if status != 200:
        record("infisical", "secrets pull", False, f"HTTP {status}: {body[:180]}", critical=True)
        return {}
    secrets = json.loads(body).get("secrets", [])
    record("infisical", "secrets pull", True, f"{len(secrets)} secrets (incl. imports)")
    # v3 raw API entries carry `secretKey`/`secretValue`; older shapes used
    # `key`/`value`. Parse both — a wrong field name here silently empties the
    # dict and every vault-dependent probe is skipped as "not in vault".
    parsed: dict = {}
    for s in secrets:
        key = (s.get("secretKey") or s.get("key") or "").upper()
        if not key:
            continue
        value = s.get("secretValue")
        if value is None:
            value = s.get("value", "")
        parsed[key] = value
    return parsed


# ── Probes ───────────────────────────────────────────────────────────────────

def probe_upstash_chain(sec: dict) -> None:
    suffixes = ["", "SECONDARY_", "TERTIARY_", "QUATERNARY_", "QUINARY_"]
    for suffix in suffixes:
        url = sec.get(f"UPSTASH_REDIS_{suffix}REST_URL", "")
        token = sec.get(f"UPSTASH_REDIS_{suffix}REST_TOKEN", "")
        label = (suffix.rstrip("_") or "primary").lower()
        if not url or not token:
            record("upstash", f"ping[{label}]", None, "no REST creds in vault — account absent")
            continue
        status, body, _ = http("POST", f"{url}/ping", headers={"Authorization": f"Bearer {token}"})
        ok = status == 200 and "pong" in body.lower()
        # বাংলা মন্তব্য (#2452): 500k দৈনিক free-tier কোটা এক্সহস্ট হলে Upstash
        # `ERR max requests limit exceeded` ফেরায় — এটি আউটেজ নয়, ক্যাপাসিটি ঘটনা
        # (UTC মধ্যরাতে রিসেট)। রাতের সুইপে যেন কেউ ভুল বুঝে অন্য দিকে না তাকায়,
        # সে জন্য আলাদা স্পষ্ট বার্তা।
        if not ok and "max requests limit" in body:
            record(
                "upstash",
                f"ping[{label}]",
                ok,
                "দৈনিক কোটা এক্সহস্ট (free tier 500k/day) — UTC মধ্যরাতে রিসেট হবে; "
                "প্ল্যান আপগ্রেড বা লোড-শিফট দরকার (#2452)",
                critical=(label == "primary"),
            )
            continue
        record(
            "upstash",
            f"ping[{label}]",
            ok,
            f"HTTP {status}: {body[:120]}" if not ok else f"HTTP {status} PONG",
            critical=(label == "primary" and not ok),
        )


def probe_render() -> None:
    # Service ↔ key map (verified live; each service lives on a different
    # Render account, so its own API key must be used):
    #   tower → Paykari · primary → KEY_1 · worker → KEY_2 · scraper → KEY_3
    services = [
        ("tower", "RENDER_MCP_SERVICE_ID", "RENDER_API_PAYKARI"),
        ("primary", "RENDER_PRIMARY_SVC_ID", "RENDER_API_KEY_1"),
        ("worker", "RENDER_WORKER_SVC_ID", "RENDER_API_KEY_2"),
        ("scraper", "RENDER_SCRAPER_SVC_ID", "RENDER_API_KEY_3"),
    ]
    seen_keys = set()
    for _, _, key_env in services:
        if key_env in seen_keys:
            continue
        seen_keys.add(key_env)
        api_key = os.environ.get(key_env, "")
        if not api_key:
            record("render", f"auth[{key_env}]", None, f"{key_env} not set in Actions secrets")
            continue
        status, body, _ = http(
            "GET", "https://api.render.com/v1/services?limit=1", headers={"Authorization": f"Bearer {api_key}"}
        )
        record("render", f"auth[{key_env}]", status == 200, f"HTTP {status}")
    for name, svc_env, key_env in services:
        svc_id = os.environ.get(svc_env, "") or os.environ.get(svc_env.replace("_SVC_ID", "_SERVICE_ID"), "")
        api_key = os.environ.get(key_env, "")
        if not svc_id or not api_key:
            record("render", f"deploy[{name}]", None, f"{svc_env}/{key_env} not set")
            continue
        status, body, _ = http(
            "GET",
            f"https://api.render.com/v1/services/{svc_id}/deploys?limit=1",
            headers={"Authorization": f"Bearer {api_key}"},
        )
        if status != 200:
            record("render", f"deploy[{name}]", False, f"HTTP {status}: {body[:120]}")
            continue
        deploys = json.loads(body)
        latest = (deploys[0].get("deploy", {}) if deploys else {}) or {}
        state = latest.get("status", "unknown")
        if state in ("live", "deactivated"):
            record("render", f"deploy[{name}]", True, f"latest deploy status={state}")
        elif state in ("build_in_progress", "update_in_progress", "pre_deploy", "queued", "prepare", "activating"):
            # Rolling deploys are normal operation, not outages — WARN instead
            # of failing (transient noise flooded tracker issue #1810).
            record("render", f"deploy[{name}]", None, f"deploy in progress (transient): {state}")
        else:
            # বাংলা মন্তব্য (#2386): ব্যর্থ deploy ≠ নিচ্ছে সার্ভিস — Render আগের ভার্সনে
            # রোলব্যাক রাখে। আসল আউটেজ আর re-deploy-দরকার আলাদা করতে শ্রেণিবিভাগ:
            #   suspended   → সার্ভিস বন্ধ, owner resume করবে (WARN ব্যান্ড, alert=True)
            #   health 2xx  → পুরনো ভার্সন লাইভ, শুধু re-deploy দরকার (WARN ব্যান্ড, alert=True)
            #   health fail → আসল আউটেজ (FAIL)
            svc_status, svc_body, _ = http(
                "GET", f"https://api.render.com/v1/services/{svc_id}",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            service = {}
            if svc_status == 200:
                try:
                    service = json.loads(svc_body).get("service") or {}
                except ValueError:
                    service = {}
            details = service.get("serviceDetails") or {}
            if details.get("suspended") == "suspended":
                record("render", f"deploy[{name}]", None,
                       f"latest deploy status={state}; service suspended — owner must resume in Render dashboard",
                       alert=True)
                continue
            base = details.get("url") or ""
            health_status = 0
            if isinstance(base, str) and base.startswith("https://"):
                root = base.rstrip("/")
                health_status, _, _ = http("GET", f"{root}/health")
                if not 200 <= health_status < 300:
                    # /health না থাকলে রুট fallback — যেকোনো 2xx-ই "পুরনো ভার্সন লাইভ" প্রমাণ
                    alt, _, _ = http("GET", f"{root}/")
                    if 200 <= alt < 300:
                        health_status = 200
            if 200 <= health_status < 300:
                record("render", f"deploy[{name}]", None,
                       f"latest deploy status={state} but previous version is serving (health 200) — "
                       "re-deploy needed, no outage",
                       alert=True)
            else:
                record("render", f"deploy[{name}]", False,
                       f"latest deploy status={state}; service health HTTP {health_status}")


def probe_tower(sec: dict) -> None:
    base = os.environ.get("RENDER_MCP_URL", "") or sec.get("MCP_URL", "")
    api_key = sec.get("MCP_API_KEY", "") or sec.get("MCP_ADMIN_KEY", "")
    if not base:
        record("mcp-tower", "initialize", None, "RENDER_MCP_URL/MCP_URL unavailable")
        return
    if base.endswith("/"):
        base = base.rstrip("/")
    status, body, headers = http(
        "POST",
        f"{base}/mcp",
        headers={
            "Authorization": f"Bearer {api_key}" if api_key else "",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2025-03-26",
            "Accept": "application/json, text/event-stream",
        },
        body=json_body({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "platform-agent-sweep", "version": "1.0"},
        }}),
    )
    session = headers.get("Mcp-Session-Id") or headers.get("mcp-session-id")
    ok = status == 200 and bool(session)
    record("mcp-tower", "initialize", ok, f"HTTP {status}, session={'yes' if session else 'no'}" if ok else f"HTTP {status}: {body[:160]}")


def probe_cloudflare(sec: dict) -> None:
    # Vault is the source of truth (charter §Check protocol 3): prefer the
    # vault value; the Actions secret is only a fallback and may drift stale.
    token = sec.get("CLOUDFLARE_API_TOKEN", "") or os.environ.get("CLOUDFLARE_API_TOKEN", "")
    if token:
        status, body, _ = http(
            "GET", "https://api.cloudflare.com/client/v4/user/tokens/verify",
            headers={"Authorization": f"Bearer {token}"},
        )
        ok = status == 200 and '"success":true' in body.replace(" ", "")
        record("cloudflare", "api-token verify", ok, f"HTTP {status}: {body[:140]}" if not ok else f"HTTP {status} active")
    # Global-key accounts (primary + secondary/tertiary/quaternary/quinary)
    for prefix in ["", "SECONDARY_", "TERTIARY_", "QUATERNARY_", "QUINARY_"]:
        email = sec.get(f"CLOUDFLARE_{prefix}EMAIL", "")
        key = sec.get(f"CLOUDFLARE_{prefix}GLOBAL_API_KEY", "")
        label = (prefix.rstrip("_") or "primary").lower()
        if not email or not key:
            record("cloudflare", f"user[{label}]", None, "no global key in vault")
            continue
        status, body, _ = http(
            "GET", "https://api.cloudflare.com/client/v4/user",
            headers={"X-Auth-Email": email, "X-Auth-Key": key},
        )
        ok = status == 200 and '"success":true' in body.replace(" ", "")
        record("cloudflare", f"user[{label}]", ok, f"HTTP {status}: {body[:120]}" if not ok else f"HTTP {status} ok")


def probe_supabase(sec: dict) -> None:
    url = sec.get("SUPABASE_URL", "").rstrip("/")
    key = sec.get("SUPABASE_KEY", "")
    if not url or not key:
        record("supabase", "auth health", None, "SUPABASE_URL/KEY not in vault")
    else:
        status, body, _ = http("GET", f"{url}/auth/v1/health", headers={"apikey": key})
        record("supabase", "auth health", status == 200, f"HTTP {status}: {body[:140]}" if status != 200 else f"HTTP {status}")
    # বাংলা মন্তব্য (#2453): সুইপ এখন পর্যন্ত শুধু auth সাব-সিস্টেম দেখত — realtime
    # UNHEALTHY হলে ধরা পড়ত না (কভারেজ গ্যাপ)। management API-র সাব-সার্ভিস
    # হেলথ প্রোব যোগ করা হলো: services=realtime,auth,rest,db,storage।
    mgmt_token = sec.get("SUPABASE_ACCESS_TOKEN", "")
    if not mgmt_token:
        record("supabase", "service health", None, "SUPABASE_ACCESS_TOKEN not in vault")
        return
    ref = url.replace("https://", "").split(".")[0] if url.startswith("https://") else ""
    if not ref:
        record("supabase", "service health", None, "project ref parse fail from SUPABASE_URL")
        return
    status, body, _ = http(
        "GET",
        f"https://api.supabase.com/api/v1/projects/{ref}/health?services=realtime,auth,rest,db,storage",
        headers={"Authorization": f"Bearer {mgmt_token}", "Accept": "application/json"},
    )
    if status != 200 or not body.strip().startswith("["):
        # বাংলা মন্তব্য: management API কিছু এজ/রিজিয়ন থেকে HTML docs পেজ ফেরায়
        # (ভেরিফায়েড: HKG এজ) — সেটা ইউজার-ল্যান্ড সমস্যা নয়, সৎভাবে রিপোর্ট।
        record("supabase", "service health", None, f"management API unreachable/HTML (HTTP {status}) — sub-service probe skipped")
        return
    try:
        services = json.loads(body)
    except Exception:
        record("supabase", "service health", None, "management API non-JSON response")
        return
    for svc in services:
        name = svc.get("name", "unknown")
        healthy = svc.get("healthy")
        record(
            "supabase",
            f"{name} health",
            healthy is True,
            f"{name}={'HEALTHY' if healthy else 'UNHEALTHY'}" + ("" if healthy else " — restart/সাপোর্ট টিকেট দরকার (#2453)"),
            critical=(name == "db" and healthy is not True),
        )


def probe_kaggle(sec: dict) -> None:
    pool = sec.get("KAGGLE_API_TOKENS", "") or sec.get("KAGGLE_API_TOKEN", "")
    if not pool:
        record("kaggle", "competitions list", None, "no KAGGLE_API_TOKENS in vault")
        return
    first = pool.split(",")[0].strip()
    # বাংলা মন্তব্য (#2483/#2456): Kaggle-এর নতুন KGAT_ Bearer ফরম্যাট সমর্থন।
    # পুরনো প্রোব শুধু classic Basic-auth (user:key / user_key) পার্স করত, ফলে
    # vault-এর সচল KGAT_ টোকেনও ভুল পার্স হয়ে মিথ্যা 401 রিপোর্ট করত
    # (#2483-এর kaggle failure-এর root cause — টোকেন সচল, প্রোব ছিল পুরনো)।
    if first.startswith("KGAT_"):
        auth_headers = {"Authorization": f"Bearer {first}"}
    elif ":" in first:
        user, token_key = first.split(":", 1)
        auth = base64.b64encode(f"{user}:{token_key}".encode()).decode()
        auth_headers = {"Authorization": f"Basic {auth}"}
    elif "_" in first:
        user, token_key = first.split("_", 1)
        auth = base64.b64encode(f"{user}:{token_key}".encode()).decode()
        auth_headers = {"Authorization": f"Basic {auth}"}
    else:
        record("kaggle", "competitions list", False, "token format unexpected (expected KGAT_, user:key or user_key)")
        return
    status, body, _ = http(
        "GET", "https://www.kaggle.com/api/v1/competitions/list?page=1",
        headers=auth_headers,
    )
    record("kaggle", "competitions list", status == 200, f"HTTP {status}: {body[:140]}" if status != 200 else f"HTTP {status} ok")


def probe_ai_providers(sec: dict) -> None:
    def models(name: str, url: str, key: str, headers: dict | None = None, ok_contains: str = '"data"') -> None:
        if not key:
            record(name, "models list", None, "key not in vault")
            return
        status, body, _ = http("GET", url, headers=headers or {"Authorization": f"Bearer {key}"})
        if status == 200 and ok_contains in body:
            record(name, "models list", True, f"HTTP {status}")
            return
        # #2625 (লাইভ-প্রোব প্রমাণসহ শ্রেণীবিভাগ): 403 ≠ credential/প্রোভাইডার আউটেজ।
        # CI-runner ও non-CI egress উভয় থেকে groq/cerebras-এ 403 পাওয়া যায় (CF-1010 পেজ +
        # JSON Forbidden) — অর্থাৎ provider-side/WAF, retry-যোগ্য নয়। 401-ই একমাত্র
        # credential-ফেইল সিগন্যাল; 5xx/টাইমআউট-ই আসল প্রোভাইডার-ট্রাবল।
        if status == 403:
            sig = "WAF/bot-block (CF-1010-family)" if ("cloudflare" in body.lower() or "1010" in body) else "provider-side 403 Forbidden"
            record(name, "models list", None,
                   f"HTTP 403 — environment-skip: {sig}; egress/network নির্বিশেষে স্থায়ী (লাইভ-প্রোব ২ নেটওয়ার্কে)। "
                   "প্রোভাইডার আউটেজ নয় — allow-listed egress থেকে ম্যানুয়াল প্রোব করুন")
        elif status == 401:
            # বাংলা (#3260): 401 AUTH_INVALID = credentials issue (known, tracked
            # separately in #3228 for groq), not a platform outage. WARN (alert=True)
            # so the creds issue is tracked + visible, but pipeline stays green.
            # Root-cause: treating 401 as FAIL made nightly-ops RED for known
            # invalid creds — pipeline noise. WARN = actionable but non-blocking.
            record(name, "models list", None,
                   "HTTP 401 — AUTH_INVALID: key revoked/expired (tracked in #3228 for groq); "
                   "rotate key in vault to resolve. WARN — not a platform outage (#3260)",
                   alert=True)
        else:
            record(name, "models list", False, f"HTTP {status}: {body[:140]}")

    models("groq", "https://api.groq.com/openai/v1/models", sec.get("GROQ_API_KEY", ""))
    models("openai", "https://api.openai.com/v1/models", sec.get("OPENAI_API_KEY", ""))
    models("cerebras", "https://api.cerebras.ai/v1/models", sec.get("CEREBRAS_API_KEY", ""))
    # বাংলা মন্তব্য (#2456): Mistral প্রোব অনুপস্থিত ছিল — vault-এ সচল
    # MISTRAL_API_KEY থাকা সত্ত্বেও প্ল্যাটফর্মটি কেউ মনিটর করছে না।
    # লাইভ যাচাইকৃত: GET https://api.mistral.ai/v1/models → HTTP 200।
    models("mistral", "https://api.mistral.ai/v1/models", sec.get("MISTRAL_API_KEY", ""))
    gemini = sec.get("GEMINI_API_KEY", "")
    if gemini:
        # বাংলা (#25): Google key-এ HTTP-referrer restriction হলে referer ফাঁকা
        # প্রোব 403 "Requests from referer <empty> are blocked." পায় (BOT_PROTECTION
        # নয় — key-config)। সৎ, বর্ণনামূলক referer (এই প্রোবের origin) পাঠানো হয়।
        # বাংলা মন্তব্য (#1595 follow-up): key শুধু x-goog-api-key header-এ — URL-এ নয়।
        models("gemini", "https://generativelanguage.googleapis.com/v1beta/models", gemini,
               {"x-goog-api-key": gemini, "Referer": "https://github.com/SaifulHaqueNiloy/supremeai"}, '"models"')
    else:
        record("gemini", "models list", None, "key not in vault")
    firecrawl = sec.get("FIRECRAWL_API_KEY", "")
    if firecrawl:
        # The credit-usage endpoint only accepts GET (POST → HTTP 405).
        status, body, _ = http(
            "GET", "https://api.firecrawl.dev/v2/team/credit-usage",
            headers={"Authorization": f"Bearer {firecrawl}"},
        )
        record("firecrawl", "credit usage", status == 200, f"HTTP {status}: {body[:140]}" if status != 200 else f"HTTP {status}")
    else:
        record("firecrawl", "credit usage", None, "key not in vault")


def probe_github() -> None:
    token = os.environ.get("GITHUB_TOKEN", "")
    status, _body, _ = http("GET", "https://api.github.com/rate_limit", headers={"Authorization": f"Bearer {token}"})
    record("github", "rate_limit", status == 200, f"HTTP {status}")


# ── Mirror freshness (#2130) ──────────────────────────────────────────────────

# #1339: the old full-repo mirror (paykaribazaronline/supremeai) and the old
# origin (SaifulHaqueNiloy/supremeai) no longer exist (both HTTP 404), so every
# nightly sweep failed on "cannot read pushed_at: HTTP 404". The live mirror
# pair is now supremeai <-> supremeai-public (scripts/ops/public_mirror_sync.py,
# PUBLIC_REPO). Both are env-overridable so a future move needs no code change.
MIRROR_TARGET_REPO = os.environ.get("MIRROR_TARGET_REPO", "Supremeai-bd/supremeai-public")
MIRROR_ORIGIN_REPO = os.environ.get("MIRROR_ORIGIN_REPO", os.environ.get("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
GITLAB_PROJECT_PATH = "paykaribazaronline%2Fsupremeai"


def _age_hours_since(iso_ts: str) -> float | None:
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0
    except Exception:
        return None


def probe_mirror(sec: dict) -> None:
    """Mirror freshness detection (target + gitlab) — issue #2130.
    Public-API only; the sync actuator lives in the agent-11 3h cron daemon.
    Thresholds: <=6h OK, 6-24h WARN, >24h FAIL."""
    gh_headers = {"Authorization": f"Bearer {os.environ.get('GITHUB_TOKEN', '')}"} if os.environ.get("GITHUB_TOKEN") else {}
    status, body, _ = http("GET", f"https://api.github.com/repos/{MIRROR_TARGET_REPO}", headers=gh_headers)
    if status != 200:
        record("mirror", "target freshness", False, f"cannot read pushed_at: HTTP {status}")
    else:
        age = _age_hours_since(json.loads(body).get("pushed_at", ""))
        if age is None:
            record("mirror", "target freshness", False, "pushed_at parse error")
        elif age <= 6:
            record("mirror", "target freshness", True, f"last push {age:.1f}h ago")
        elif age <= 24:
            # #2625: WARN ব্যান্ড এখন সত্যিকারের অ্যাকশনেবল — alert=True হলে upsert-র
            # ⚠️ সেকশনে যাবে (issue-এ পৌঁছাবে), exit-code-এ ফেইল হবে না।
            record("mirror", "target freshness", None, f"target {age:.1f}h behind — WARN", alert=True)
        else:
            record("mirror", "target freshness", False, f"target {age:.1f}h behind origin")

    gitlab_token = sec.get("GITLAB_PAT", "") or sec.get("GITLAB_PROJECT_ACCESS_TOKEN", "")
    if not gitlab_token:
        record("mirror", "gitlab freshness", None, "pending owner credential (#2130) — no GitLab token in vault")
        return
    status, body, _ = http(
        "GET",
        f"https://gitlab.com/api/v4/projects/{GITLAB_PROJECT_PATH}/repository/commits?ref_name=main&per_page=1",
        headers={"PRIVATE-TOKEN": gitlab_token},
    )
    if status != 200:
        record("mirror", "gitlab freshness", False, f"HTTP {status}")
        return
    try:
        age = _age_hours_since(json.loads(body)[0].get("committed_date", ""))
    except Exception as exc:
        record("mirror", "gitlab freshness", False, f"parse error: {exc}")
        return
    if age is None:
        record("mirror", "gitlab freshness", False, "committed_date parse error")
    elif age <= 6:
        record("mirror", "gitlab freshness", True, f"last commit {age:.1f}h ago")
    elif age <= 24:
        record("mirror", "gitlab freshness", None, f"gitlab {age:.1f}h behind — WARN", alert=True)
    else:
        record("mirror", "gitlab freshness", False, f"gitlab {age:.1f}h stale")


# ── GitHub issue (dedup) ─────────────────────────────────────────────────────

def gh_api(method: str, path: str, payload=None):
    token = os.environ.get("GITHUB_TOKEN", "")
    status, body, _ = http(
        method, f"https://api.github.com{path}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        body=json_body(payload) if payload is not None else None,
    )
    try:
        return status, json.loads(body)
    except Exception:
        return status, {"raw": body[:300]}


def ensure_label() -> None:
    gh_api("POST", f"/repos/{REPO}/labels", {
        "name": ISSUE_LABEL, "color": "F9A825",
        "description": "External platform issue — routes to platform-agent (agent-11)",
    })


def upsert_issue(failures: list[dict], run_url: str, alerts: list[dict] | None = None) -> None:
    if not failures and not alerts:
        return
    ensure_label()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"- **{f['platform']}** — `{f['check']}`: {f['detail']}" for f in failures]
    # #2625: ⚠️ অ্যালার্ট সেকশন — WARN-ব্যান্ড (mirror 6-24h) এখন upsert-পাথে পৌঁছায়,
    # নীরবে ⏭️-এ ডুবে থাকত না।
    if alerts:
        lines += ["", "### ⚠️ Alerts (WARN — এখনো FAIL নয়)"] + [
            f"- **{a['platform']}** — `{a['check']}`: {a['detail']}" for a in alerts
        ]
    body = (
        f"Automated sweep failure report ({now}).\n\n"
        + "\n".join(lines)
        + (f"\n\n[Sweep run log]({run_url})" if os.environ.get("GITHUB_RUN_ID") else "")
        + "\n\n"
        + "Rules: `AGENTS.md` → `রোল: watcher` — platform-agent (agent-11) owns diagnosis, fix-if-possible, and platform-side config changes (owner approval for destructive/billing)."
    )
    q = urllib.parse.quote(f'repo:{REPO} state:open type:issue in:title "{ISSUE_TITLE_PREFIX}"')
    status, data = gh_api("GET", f"/search/issues?q={q}&per_page=1")
    items = (data.get("items") or []) if status == 200 else []
    if items:
        number = items[0]["number"]
        gh_api("POST", f"/repos/{REPO}/issues/{number}/comments", {"body": body})
        print(f"updated existing issue #{number}")
    else:
        status, data = gh_api("POST", f"/repos/{REPO}/issues", {
            "title": f"{ISSUE_TITLE_PREFIX} {len(failures)} platform check(s) failing — {now}",
            "body": body, "labels": [ISSUE_LABEL],
        })
        if status in (200, 201):
            print(f"created issue #{data.get('number')}")
        else:
            print(f"issue creation FAILED (HTTP {status}): {json.dumps(data)[:400]}")


# ── Main ─────────────────────────────────────────────────────────────────────

# বাংলা মন্তব্য (#46/#26): সব চেক পাস হলে পুরনো ওপেন tracker issue রিকভারি-প্রমাণ
# কমেন্ট + ক্লোজ — daily-quota-reset-এর পর stale tracker আর অফুরত ভাবে রেখে
# দেয় না (আগে upsert শুধু কমেন্ট করত, ক্লোজ কখনো নয়)।
def close_recovered_tracker(run_url: str) -> None:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    q = urllib.parse.quote(f'repo:{REPO} state:open type:issue in:title "{ISSUE_TITLE_PREFIX}"')
    status, data = gh_api("GET", f"/search/issues?q={q}&per_page=1")
    items = (data.get("items") or []) if status == 200 else []
    if not items:
        return
    number = items[0]["number"]
    body = (
        f"✅ **All platform checks recovered** ({now}) — sweep green, no failures or alerts.\n\n"
        + (f"[Sweep run log]({run_url})\n\n" if run_url else "")
        + "_স্বয়ংক্রিয়ভাবে: `platform_agent_check.py` — full recovery-এ auto-close (stale tracker drift বন্ধ, #46/#26)।_"
    )
    st, _ = gh_api("POST", f"/repos/{REPO}/issues/{number}/comments", {"body": body})
    if st not in (200, 201):
        print(f"recovery-comment FAILED issue #{number} HTTP {st}")
        return
    st, _ = gh_api("PATCH", f"/repos/{REPO}/issues/{number}", {"state": "closed", "state_reason": "completed"})
    if st == 200:
        print(f"recovered → closed issue #{number}")
    else:
        print(f"close FAILED issue #{number} HTTP {st}")

# বাংলা মন্তব্য (#2715): রিপোর্ট-টেবিলের সারি-ক্রম রান-জুড়ে স্থিতিশীল রাখতে
# প্ল্যাটফর্ম-অনুযায়ী ক্যানোনিকাল অর্ডার — সমান্তরাল রানে সমাপ্তি-ক্রম যা-ই হোক।
PROBE_CANONICAL_ORDER = ["upstash", "render", "mcp-tower", "cloudflare", "supabase",
                         "kaggle", "groq", "openai", "gemini", "mistral", "cerebras",
                         "github", "mirror"]


def main() -> int:
    token = infisical_login()
    sec = infisical_secrets(token)

    # বাংলা মন্তব্য (#2715): ৯টি প্রোব আগে সিকোয়েন্সিয়াল চলত — ধীর প্রোব পুরো রান
    # টেনে নিত (mirror git-fetch ইত্যাদি)। এখন ThreadPoolExecutor-এ সমান্তরাল —
    # network-bound কাজ, তাই default ৪ worker যথেষ্ট (SWEEP_MAX_WORKERS টিউনযোগ্য)।
    # থ্রেড-সেফটি: record() শুধু list.append করে — CPython-এ GIL-atomic; প্রোবগুলো
    # পারস্পরিক স্টেট শেয়ার করে না (শুধু পঠন: env/sec)। deep-audit (#2459) এই
    # প্যাটার্ন ইতোমধ্যেই প্রমাণ করেছে।
    probe_jobs = [
        lambda: probe_upstash_chain(sec),
        lambda: probe_render(),
        lambda: probe_tower(sec),
        lambda: probe_cloudflare(sec),
        lambda: probe_supabase(sec),
        lambda: probe_kaggle(sec),
        lambda: probe_ai_providers(sec),
        lambda: probe_github(),
        lambda: probe_mirror(sec),
    ]
    try:
        max_workers = max(1, int(os.getenv("SWEEP_MAX_WORKERS", "4")))
    except ValueError:
        max_workers = 4
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(job) for job in probe_jobs]
        for fut in futs:
            try:
                fut.result()
            except Exception as exc:
                # বাংলা মন্তব্য: এক প্রোবের ক্র্যাশ পুরো sweep ভাঙবে না — সৎ FAIL রেকর্ড
                record("probe-engine", "exception", False, f"{type(exc).__name__}: {exc}", critical=True)

    # বাংলা মন্তব্য: সমাপ্তি-ক্রম-নিরপেক্ষ স্থিতিশীল রিপোর্ট-অর্ডার
    order = {p: i for i, p in enumerate(PROBE_CANONICAL_ORDER)}
    results.sort(key=lambda r: order.get(r["platform"], len(order)))

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    failed = [r for r in results if r["ok"] is False]
    skipped = [r for r in results if r["ok"] is None]
    passed = [r for r in results if r["ok"] is True]

    summary_lines = ["## 🛰️ Platform-Agent Sweep (agent-11)", f"**When:** {now}", "",
        "| Result | Platform | Check | Detail |", "|---|---|---|---|"]
    for r in results:
        icon = "✅" if r["ok"] is True else ("❌" if r["ok"] is False else "⏭️")
        summary_lines.append(f"| {icon} | {r['platform']} | `{r['check']}` | {r['detail']} |")
    summary_lines += ["", f"**Totals:** {len(passed)} passed · {len(failed)} failed · {len(skipped)} skipped"]
    report = "\n".join(summary_lines)
    print(report)
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as fh:
            fh.write(report + "\n")

    run_url = f"https://github.com/{REPO}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
    alerts = [r for r in results if r.get("alert")]
    if failed or alerts:
        upsert_issue(failed, run_url, alerts=alerts)
    else:
        close_recovered_tracker(run_url)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
