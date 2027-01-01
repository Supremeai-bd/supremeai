#!/usr/bin/env python3
"""Weekly synthetic check: Infisical RAW vault contract (issue #434).

বাংলা: প্রোডাকশন ব্যাকএন্ড v3 RAW API (/api/v3/secrets/raw/...) ব্যবহার করে —
স্ট্যান্ডার্ড v1 listSecrets রুটে vendor blind-index বাগ আছে (404/empty)।
এই চেক প্রমাণ করে: (১) universal-auth লগইন, (২) raw লিস্টিং ≥100 সিক্রেট,
(৩) বুট-ক্রিটিকাল কী raw get-by-key-তে পাওয়া যাচ্ছে। Raw পথ ভাঙলে
ব্যর্থতা — Sep-14 crash-loop-এর আগেই সতর্কতা।

English: read-only weekly guard. Exits 0 only when the LIVE production path
(v3 raw) lists >= 100 prod secrets and serves the boot-critical probe keys.
The v1 standard route's status is reported informationally (documented vendor
bug in #434) — informational only, so the weekly signal stays meaningful.

Usage:
  INFISICAL_CLIENT_ID=... INFISICAL_CLIENT_SECRET=... INFISICAL_PROJECT_ID=... \
      python scripts/maintenance/check_infisical_vault_synth.py
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

API = "https://app.infisical.com"
RAW_API = f"{API}/api/v3/secrets/raw"
MIN_EXPECTED_SECRETS = 100
# Boot-critical keys required at startup (proven live on the raw path).
PROBE_KEYS = ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")

# --- Vault-hygiene findings (#3247) -------------------------------------------
# The synth check above proves the vault is *reachable*; these constants drive
# the hygiene pass over the listed values: a present-but-dead GitHub credential
# (401), prod URL keys pointing at a suspended Render service or localhost, a
# token stored under the repo-path name GH_REPO, and distinct-purpose admin
# credentials accidentally sharing one value. Values are only ever compared /
# probed in memory — findings print key NAMES and public hosts, never values.
GITHUB_PROBE_URL = "https://api.github.com/rate_limit"
GITHUB_EXACT_KEYS = frozenset({"GITHUB_TOKEN", "GH_TOKEN", "GITHUB_PAT"})
LOCALHOST_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# Distinct-purpose credentials that must never share a value (issue #3247 #4:
# admin login, MCP admin, tower auth and the webhook secret were one value).
SHARED_CREDENTIAL_KEYS = (
    "ADMIN_PASSKEY",
    "ADMIN_PASSWORD",
    "INTERNAL_API_KEY",
    "MCP_ADMIN_KEY",
    "MCP_API_KEY",
    "MCP_TOWER_AUTH_TOKEN",
    "STEALTH_WEBHOOK_SECRET",
    "SUPREMEAI_ADMIN_LOGIN_PASSWORD",
    "SUPREMEAI_ADMIN_PASSWORD",
    "TAURI_SIGNING_PRIVATE_KEY_PASSWORD",
    "TOWER_AUTH_TOKEN",
)
_GITHUB_TOKEN_SHAPE = re.compile(r"^(ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})$")


def secret_value_map(secrets: object) -> dict[str, str]:
    """Name → value map from a raw-listing payload (names kept even when empty)."""
    values: dict[str, str] = {}
    if not isinstance(secrets, list):
        return values
    for entry in secrets:
        if not isinstance(entry, dict):
            continue
        name = entry.get("secretKey") or entry.get("key") or entry.get("name") or ""
        if not isinstance(name, str) or not name:
            continue
        value = entry.get("secretValue")
        if value is None:
            value = entry.get("value")
        values[name] = value if isinstance(value, str) else "" if value is None else str(value)
    return values


def github_token_key_names(values: dict[str, str]) -> list[str]:
    """Vault key names whose values are GitHub credentials worth a liveness probe."""
    names = [
        name
        for name in values
        if name in GITHUB_EXACT_KEYS
        or (name.startswith("GITHUB_") and name.endswith("_PAT"))
    ]
    return sorted(names)


def classify_github_status(status: int | None) -> str:
    """Mirror Tower key_probe verdicts: only explicit 401 is invalid (dead key)."""
    if status is None:
        return "unknown"
    if 200 <= status < 300:
        return "valid"
    if status == 401:
        return "invalid"
    return "unknown"


def _url_hostname(value: str) -> str:
    try:
        return (urllib.parse.urlparse(value).hostname or "").lower()
    except ValueError:
        return ""


def find_localhost_url_keys(values: dict[str, str]) -> list[str]:
    """Prod URL/URI keys pointing at localhost — wrong in the prod vault (#3247 #3)."""
    return sorted(
        name
        for name, value in values.items()
        if name.endswith(("_URL", "_URI"))
        and _url_hostname(value) in LOCALHOST_HOSTS
    )


def find_shared_credential_groups(values: dict[str, str]) -> list[list[str]]:
    """Distinct-purpose admin credentials sharing one non-empty value (#3247 #4)."""
    by_value: dict[str, list[str]] = {}
    for name in SHARED_CREDENTIAL_KEYS:
        value = values.get(name, "")
        if value:
            by_value.setdefault(value, []).append(name)
    return [sorted(names) for names in by_value.values() if len(names) > 1]


def is_token_shaped(value: str) -> bool:
    return bool(_GITHUB_TOKEN_SHAPE.match(value.strip()))


def render_origins(values: dict[str, str]) -> list[tuple[str, list[str]]]:
    """Distinct https://*.onrender.com origins referenced by URL/URI keys (#3247 #2)."""
    origins: dict[str, list[str]] = {}
    for name, value in values.items():
        if not name.endswith(("_URL", "_URI")):
            continue
        host = _url_hostname(value)
        if host.endswith(".onrender.com"):
            parsed = urllib.parse.urlparse(value)
            origin = f"https://{parsed.netloc}"
            origins.setdefault(origin, []).append(name)
    return [(origin, sorted(names)) for origin, names in sorted(origins.items())]


def is_suspended_render(headers: dict[str, str]) -> bool:
    """Render answers suspended services with `x-render-routing: suspend`."""
    for key, value in headers.items():
        if key.lower() == "x-render-routing" and value.strip().lower() == "suspend":
            return True
    return False


def _login() -> str:
    body = json.dumps({
        "clientId": os.environ.get("INFISICAL_CLIENT_ID", ""),
        "clientSecret": os.environ.get("INFISICAL_CLIENT_SECRET", ""),
    }).encode()
    req = urllib.request.Request(
        f"{API}/api/v1/auth/universal-auth/login",
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "SupremeAI-Infisical-Synth/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
        return json.loads(r.read())["accessToken"]


def _get_json(url: str, token: str) -> tuple[int, dict]:
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": "SupremeAI-Infisical-Synth/1.0",
        },
    )
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
                return r.status, json.loads(r.read())
        except Exception as exc:
            last_exc = exc
            time.sleep(2)
    raise RuntimeError(f"GET {url} failed after retries: {last_exc}")


def _strict_http_status(
    url: str, headers: dict[str, str] | None = None, method: str = "GET"
) -> tuple[int | None, dict[str, str]]:
    """One-shot probe returning (status, headers) — never reads/prints bodies.

    HTTPError still carries a status + headers (401 from GitHub, the suspended
    routing header from Render), so those are first-class results, not failures.
    Transport errors collapse to (None, {}) — callers classify as unknown.
    """
    req = urllib.request.Request(
        url,
        headers=headers or {},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:  # nosec B310 - fixed https probe URLs
            return r.status, dict(r.headers.items())
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()) if exc.headers else {}
    except Exception:  # probe outcome is the (None) verdict, not a traceback
        return None, {}


def _probe_github_token(value: str) -> int | None:
    status, _headers = _strict_http_status(
        GITHUB_PROBE_URL,
        headers={
            "Authorization": f"Bearer {value}",
            "User-Agent": "SupremeAI-Infisical-Synth/1.0",
        },
    )
    return status


def _probe_render_origin(origin: str) -> tuple[int | None, dict[str, str]]:
    status, headers = _strict_http_status(origin + "/", method="HEAD")
    if status is None or status == 405:
        status, headers = _strict_http_status(origin + "/")
    return status, headers


from pathlib import Path


def main() -> int:
    cid = os.environ.get("INFISICAL_CLIENT_ID", "")
    csec = os.environ.get("INFISICAL_CLIENT_SECRET", "")
    wid = os.environ.get("INFISICAL_PROJECT_ID", "")
    if not (cid and csec and wid):
        for candidate in ("vault.env", ".env"):
            vpath = Path(__file__).resolve().parents[2] / candidate
            if vpath.exists():
                for line in vpath.read_text(encoding="utf-8").splitlines():
                    if "=" in line and not line.strip().startswith("#"):
                        k, _, v = line.partition("=")
                        v = v.split("#", 1)[0].strip().strip("\"'")
                        os.environ.setdefault(k.strip(), v)
        cid = os.environ.get("INFISICAL_CLIENT_ID", "")
        csec = os.environ.get("INFISICAL_CLIENT_SECRET", "")
        wid = os.environ.get("INFISICAL_PROJECT_ID", "")

    if not (cid and csec and wid):
        print("SKIP: INFISICAL_CLIENT_ID/CLIENT_SECRET/PROJECT_ID not all set")
        return 0

    # 1. Login — the same identity production uses.
    try:
        token = _login()
        print("PASS: universal-auth login")
    except Exception as exc:
        print(f"FAIL: universal-auth login: {type(exc).__name__}: {exc}")
        return 1

    # 2. RAW listing — the backend-visible secret set must stay substantial.
    code, body = _get_json(f"{RAW_API}?workspaceId={wid}&environment=prod", token)
    count = len(body.get("secrets", [])) if code == 200 else 0
    if code == 200 and count >= MIN_EXPECTED_SECRETS:
        print(f"PASS: raw listing -> {count} prod secrets (>= {MIN_EXPECTED_SECRETS})")
    else:
        print(
            f"FAIL: raw listing -> HTTP {code}, {count} secrets "
            f"(expected >= {MIN_EXPECTED_SECRETS}) — production boot path at risk (#434)"
        )
        return 1

    # 2b. Vault hygiene (#3247): reachable ≠ healthy. Dead GitHub credentials,
    # prod URLs aimed at suspended/localhost targets, a token parked under the
    # GH_REPO name, and distinct-purpose credentials sharing one value all pass
    # the count check above while production silently breaks. Findings print
    # key names (and public Render hosts) only — never secret values.
    values = secret_value_map(body.get("secrets", []))
    candidate_names = {
        name
        for name in list(values)
        if name in GITHUB_EXACT_KEYS
        or name == "GH_REPO"
        or name.endswith(("_URL", "_URI"))
        or name in SHARED_CREDENTIAL_KEYS
    }
    for name in sorted(candidate_names):
        if values.get(name):
            continue
        try:
            _code, one = _get_json(
                f"{RAW_API}/{name}?workspaceId={wid}&environment=prod", token
            )
            fetched = (one.get("secret") or {}).get("secretValue") or ""
            if isinstance(fetched, str) and fetched:
                values[name] = fetched
        except Exception as exc:  # unfetchable candidate stays unknown, not fatal here
            print(f"INFO: hygiene candidate {name} unfetchable ({type(exc).__name__}) — skipped")
            continue

    hygiene_failures: list[str] = []
    for name in github_token_key_names(values):
        value = values.get(name, "")
        if not value:
            continue
        status = _probe_github_token(value)
        verdict = classify_github_status(status)
        if verdict == "invalid":
            hygiene_failures.append(
                f"{name} is dead (GitHub probe HTTP 401) — rotate or delete it (#3247)"
            )
        elif verdict == "valid":
            print(f"PASS: GitHub credential {name} accepted by provider probe")
        else:
            print(f"INFO: GitHub credential {name} probe inconclusive (HTTP {status})")
    if is_token_shaped(values.get("GH_REPO", "")):
        hygiene_failures.append(
            "GH_REPO holds a GitHub token value, not a repo path — move it to a "
            "GITHUB_OAUTH_* name and set GH_REPO to owner/repo (#3247)"
        )
    for name in find_localhost_url_keys(values):
        hygiene_failures.append(
            f"{name} points at localhost in the prod vault (#3247)"
        )
    for group in find_shared_credential_groups(values):
        hygiene_failures.append(
            "distinct-purpose credentials share one value: " + ", ".join(group) + " (#3247)"
        )
    for origin, names in render_origins(values):
        _status, headers = _probe_render_origin(origin)
        if is_suspended_render(headers):
            hygiene_failures.append(
                f"{origin} is a suspended Render service (referenced by "
                f"{', '.join(names)}) (#3247)"
            )
    if hygiene_failures:
        for failure in hygiene_failures:
            print(f"FAIL: vault hygiene — {failure}")
        return 1

    # 3. RAW get-by-key — mirrors the backend boot fetch for boot-critical keys.
    for key in PROBE_KEYS:
        code, body = _get_json(
            f"{RAW_API}/{key}?workspaceId={wid}&environment=prod", token)
        value = (body.get("secret") or {}).get("secretValue") or ""
        if code == 200 and value:
            print(f"PASS: raw get-by-key serves {key} (200, non-empty)")
        else:
            print(
                f"FAIL: raw get-by-key {key} -> HTTP {code}, "
                f"non-empty={bool(value)} — boot fail-closed risk (#434)"
            )
            return 1

    # 4. Standard v1 list route — informational vendor-bug status.
    try:
        code, _body = _get_json(
            f"{API}/api/v1/secrets?workspaceId={wid}&environment=prod", token)
        if code == 200:
            print("INFO: v1 standard listSecrets now returns 200 — vendor may have "
                  "fixed the blind-index; re-run parity and remove the raw-path "
                  "workaround flag deliberately (issue #434 acceptance).")
        else:
            print(f"INFO: v1 standard listSecrets still {code} — known vendor "
                  "blind-index bug (issue #434); v3 raw workaround remains REQUIRED.")
    except Exception as exc:
        print(f"INFO: v1 standard listSecrets probe error: {exc}")

    print("✅ Infisical RAW vault contract healthy (production parity path).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
