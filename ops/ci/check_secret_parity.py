#!/usr/bin/env python3
"""scripts/ci/check_secret_parity.py — Infisical raw vs standard path secret-key parity (Issue #1167).

বাংলা মন্তব্য:
  health_dashboard-এ Infisical raw path ৩৬৯টি সিক্রেট রিপোর্ট করে, standard
  (এনক্রিপ্টেড) path ০টি — একটি পরিচিত ভেন্ডর blind-index বাগ (issue #434)।
  raw path authoritative, কিন্তু এর মানে কারো কাছে প্যারিটি যাচাইয়ের উপায় নেই:
  raw-এ থাকা কোনো এন্ট্রি ভুল/পুরোনো/ডুপ্লিকেট হলেও কেউ ধরতে পারবে না।

  এই স্ক্রিপ্ট দুই পাথের সিক্রেট-কী (মান নয়, শুধু নাম) তালিকা তুলনা করে এবং
  অসঙ্গতি/অস্বাভাবিক বৃদ্ধি রিপোর্ট করে — কখনোই CI ব্যর্থ করে না (exit সবসময়
  ০), কারণ এটি একটি দৃশ্যমানতা/ইনভেন্টরি টুল, কোনো সঠিকতা-গেট নয় — ভেন্ডর বাগ
  ইতিমধ্যে ট্র্যাকড (#434), এই স্ক্রিপ্টের কাজ শুধু মানুষকে সতর্ক করা।

  কখনো কোনো সিক্রেট মুছে/রোটেট/রিভোক করে না — শুধু নাম পড়ে, কখনোই মান নয়।

  (#1423) প্ল্যাটফর্ম-ইনভেন্টরি: Cloudflare (Workers supremeai-core-edge + Pages
  supremeai-studio), Vercel (কনফিগার থাকলে) ও Supabase (Edge Functions secrets)
  — সব কোথাও **শুধুই সিক্রেট-নাম**; কোনো মান পড়া/লগ/রিপোর্ট নয়। প্ল্যাটফর্ম-
  ভিত্তিক honest-skip (env অনুপস্থিত), কখনো CI ব্যর্থ নয়।

Env (না থাকলে honest skip, exit 0):
    INFISICAL_CLIENT_ID, INFISICAL_CLIENT_SECRET, INFISICAL_PROJECT_ID
    INFISICAL_ENVIRONMENT (default: prod)
    CLOUDFLARE_API_TOKEN + CLOUDFLARE_ACCOUNT_ID (+ ঐচ্ছিক
      CLOUDFLARE_WORKER_NAME default supremeai-core-edge,
      CLOUDFLARE_PAGES_PROJECT default supremeai-studio)
    VERCEL_TOKEN + VERCEL_PROJECT_ID (+ ঐচ্ছিক VERCEL_TEAM_ID)
    SUPABASE_ACCESS_TOKEN + SUPABASE_PROJECT_REF

Usage:
    python scripts/ci/check_secret_parity.py --self-test
    python scripts/ci/check_secret_parity.py [--max-raw-count N] [--platforms all|infisical|cloudflare|vercel|supabase]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from typing import Any, Callable

INFISICAL_URL = "https://app.infisical.com"
CLOUDFLARE_URL = "https://api.cloudflare.com/client/v4"
VERCEL_URL = "https://api.vercel.com"
SUPABASE_URL = "https://api.supabase.com"
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

# (method, url, headers, body) -> (status, raw_bytes). Injectable for --self-test
# and for tests/ci/test_check_secret_parity.py -- no real network in tests.
Fetcher = Callable[[str, str, dict[str, str] | None, bytes | None], tuple[int, bytes]]


def default_fetcher(method: str, url: str, headers: dict[str, str] | None, body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 (fixed https host)  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def get_access_token(fetcher: Fetcher, client_id: str, client_secret: str) -> str:
    body = json.dumps({"clientId": client_id, "clientSecret": client_secret}).encode()
    status, data = fetcher(
        "POST", f"{INFISICAL_URL}/api/v1/auth/universal-auth/login", {"Content-Type": "application/json"}, body
    )
    if status != 200:
        raise RuntimeError(f"Infisical auth failed: HTTP {status}")
    token = json.loads(data).get("accessToken")
    if not token:
        raise RuntimeError("Infisical auth response missing accessToken")
    return str(token)


def resolve_workspace_id(fetcher: Fetcher, token: str, project_id_or_slug: str) -> str:
    if _UUID_RE.fullmatch(project_id_or_slug):
        return project_id_or_slug
    status, data = fetcher("GET", f"{INFISICAL_URL}/api/v1/workspace", {"Authorization": f"Bearer {token}"}, None)
    if status != 200:
        raise RuntimeError(f"Infisical workspace lookup failed: HTTP {status}")
    for ws in json.loads(data).get("workspaces", []):
        if ws.get("id") == project_id_or_slug or ws.get("slug") == project_id_or_slug:
            return str(ws["id"])
    return project_id_or_slug


def list_secret_keys(fetcher: Fetcher, token: str, workspace_id: str, environment: str, path: str) -> list[str]:
    """নামই ফেরত দেয়, মান কখনো নয়।"""
    url = f"{INFISICAL_URL}{path}?workspaceId={workspace_id}&environment={environment}&secretPath=/"
    status, data = fetcher("GET", url, {"Authorization": f"Bearer {token}"}, None)
    if status != 200:
        return []
    secrets = json.loads(data).get("secrets", [])
    return sorted(s.get("secretKey", "") for s in secrets if s.get("secretKey"))


def check_parity(fetcher: Fetcher, client_id: str, client_secret: str, project_id: str, environment: str) -> dict[str, Any]:
    token = get_access_token(fetcher, client_id, client_secret)
    workspace_id = resolve_workspace_id(fetcher, token, project_id)
    raw_keys = list_secret_keys(fetcher, token, workspace_id, environment, "/api/v3/secrets/raw")
    standard_keys = list_secret_keys(fetcher, token, workspace_id, environment, "/api/v3/secrets")
    only_in_raw = sorted(set(raw_keys) - set(standard_keys))
    only_in_standard = sorted(set(standard_keys) - set(raw_keys))
    return {
        "rawCount": len(raw_keys),
        "standardCount": len(standard_keys),
        "onlyInRaw": only_in_raw,
        "onlyInStandard": only_in_standard,
        "parity": not only_in_raw and not only_in_standard,
    }


# ── প্ল্যাটফর্ম ইনভেন্টরি (#1423) — সব সময় শুধুই নাম, কখনো মান নয় ─────────────


def list_cloudflare_secret_names(
    fetcher: Fetcher, token: str, account_id: str, worker_name: str, pages_project: str
) -> dict[str, list[str]]:
    """Cloudflare Workers + Pages সিক্রেট-নাম (মান কখনোই API-ফর্ম্যাটে ফেরত আসে না
    — Workers settings-এ শুধু binding-নাম/type; Pages-এ শুধু env-var কি-নাম)।"""
    headers = {"Authorization": f"Bearer {token}"}
    out: dict[str, list[str]] = {"worker": [], "pages": []}
    status, data = fetcher("GET", f"{CLOUDFLARE_URL}/accounts/{account_id}/workers/scripts/{worker_name}/settings", headers, None)
    if status == 200:
        bindings = json.loads(data).get("result", {}).get("bindings", [])
        out["worker"] = sorted(b.get("name", "") for b in bindings if b.get("type") == "secret_text" and b.get("name"))
    status, data = fetcher("GET", f"{CLOUDFLARE_URL}/accounts/{account_id}/pages/projects/{pages_project}", headers, None)
    if status == 200:
        configs = json.loads(data).get("result", {}).get("deployment_configs", {})
        names: set[str] = set()
        for env_name in ("production", "preview"):
            env_vars = (configs.get(env_name) or {}).get("env_vars") or {}
            names.update(k for k in env_vars if k)
        out["pages"] = sorted(names)
    return out


def list_vercel_secret_names(
    fetcher: Fetcher, token: str, project_id: str, team_id: str | None = None
) -> list[str]:
    """Vercel env-var কি-নাম — /v9/projects/{id}/env রেসপন্সে value নেই-ই
    (নাম+target-only ডিজাইন); team_id থাকলে query-তে যোগ।"""
    url = f"{VERCEL_URL}/v9/projects/{project_id}/env"
    if team_id:
        url += f"?teamId={team_id}"
    status, data = fetcher("GET", url, {"Authorization": f"Bearer {token}"}, None)
    if status != 200:
        return []
    envs = json.loads(data).get("envs", [])
    return sorted(e.get("key", "") for e in envs if e.get("key"))


def list_supabase_secret_names(fetcher: Fetcher, token: str, project_ref: str) -> list[str]:
    """Supabase Edge-Functions secrets — Management API রেসপন্সে value ফিল্ড
    থাকলেও এখানে শুধু `name` ফিল্ড পড়া হয়; মান কখনো তালিকায় যায় না।"""
    status, data = fetcher("GET", f"{SUPABASE_URL}/v1/projects/{project_ref}/secrets", {"Authorization": f"Bearer {token}"}, None)
    if status != 200:
        return []
    secrets = json.loads(data)
    if not isinstance(secrets, list):
        return []
    return sorted(s.get("name", "") for s in secrets if isinstance(s, dict) and s.get("name"))


def self_test() -> int:
    calls: list[tuple[str, str]] = []

    def fake_fetcher(method: str, url: str, headers: dict[str, str] | None, body: bytes | None) -> tuple[int, bytes]:
        calls.append((method, url))
        if "universal-auth/login" in url:
            return 200, json.dumps({"accessToken": "tok-fixture"}).encode()
        if url.split("?")[0].endswith("/api/v1/workspace"):
            return 200, json.dumps({"workspaces": [{"id": "ws-1", "slug": "proj"}]}).encode()
        if "/api/v3/secrets/raw" in url:
            return 200, json.dumps({"secrets": [{"secretKey": "A"}, {"secretKey": "B"}, {"secretKey": "C"}]}).encode()
        if "/api/v3/secrets" in url:
            return 200, json.dumps({"secrets": [{"secretKey": "A"}]}).encode()
        return 404, b"{}"

    result = check_parity(fake_fetcher, "cid", "csecret", "proj", "prod")
    assert result["rawCount"] == 3, result  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert result["standardCount"] == 1, result  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert result["onlyInRaw"] == ["B", "C"], result  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert result["onlyInStandard"] == [], result  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert result["parity"] is False, result  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert any("universal-auth/login" in u for _, u in calls), "auth must be attempted"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert any("/api/v1/workspace" in u for _, u in calls), "slug must resolve via workspace lookup"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # UUID project id skips the workspace-lookup round trip entirely.
    calls.clear()
    check_parity(fake_fetcher, "cid", "csecret", "0a1b2c3d-0000-0000-0000-000000000000", "prod")
    assert not any("/api/v1/workspace" in u for _, u in calls), "a UUID project id must not trigger a workspace lookup"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # বাংলা (#1423): প্ল্যাটফর্ম ইনভেন্টরি — শুধু নাম, মান কখনো নয় (ফিক্সচারেও মান নেই)।
    def platform_fetcher(method: str, url: str, headers: dict[str, str] | None, body: bytes | None) -> tuple[int, bytes]:
        if "/workers/scripts/supremeai-core-edge/settings" in url:
            return 200, json.dumps({"result": {"bindings": [
                {"type": "secret_text", "name": "CF_WORKER_SECRET"},
                {"type": "plain_text", "name": "CF_PUBLIC_VAR"},  # non-secret binding — বাদ
                {"type": "secret_text", "name": "CF_API_TOKEN"},
            ]}}).encode()
        if "/pages/projects/supremeai-studio" in url:
            return 200, json.dumps({"result": {"deployment_configs": {
                "production": {"env_vars": {"CF_PAGES_KEY": {}}},
                "preview": {"env_vars": {"CF_PAGES_KEY": {}, "CF_PREVIEW_ONLY": {}}},
            }}}).encode()
        if "/v9/projects/prj-vercel/env" in url:
            return 200, json.dumps({"envs": [
                {"key": "VERCEL_A", "target": ["production"]},
                {"key": "VERCEL_B", "target": ["production"]},
            ]}).encode()
        if "/v1/projects/ref-supabase/secrets" in url:
            return 200, json.dumps([
                {"name": "SUPA_FN_A", "value": None},
                {"name": "SUPA_FN_B", "value": None},
            ]).encode()
        return 404, b"{}"

    cf = list_cloudflare_secret_names(platform_fetcher, "cf-tok", "acct-1", "supremeai-core-edge", "supremeai-studio")
    assert cf["worker"] == ["CF_API_TOKEN", "CF_WORKER_SECRET"], cf  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert cf["pages"] == ["CF_PAGES_KEY", "CF_PREVIEW_ONLY"], cf  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    vc = list_vercel_secret_names(platform_fetcher, "v-tok", "prj-vercel", "team-1")
    assert vc == ["VERCEL_A", "VERCEL_B"], vc  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    sb = list_supabase_secret_names(platform_fetcher, "sb-tok", "ref-supabase")
    assert sb == ["SUPA_FN_A", "SUPA_FN_B"], sb  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert all("value" not in str(x) for x in (cf, vc, sb)), "নাম-তালিকায় কোনো মান-ফিল্ড নয়"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    print("SELF-TEST OK")
    return 0


def _run_platform_inventory(platforms: list[str]) -> None:
    """(#1423) নির্বাচিত প্ল্যাটফর্মের সিক্রেট-নাম ইনভেন্টরি — honest-skip প্রতি
    প্ল্যাটফর্মে; কোনো ব্যর্থতাই CI ব্যর্থ করে না (দৃশ্যমানতা-টুল)।"""
    wanted = set(platforms)
    if "all" in wanted:
        wanted = {"infisical", "cloudflare", "vercel", "supabase"}

    if "cloudflare" in wanted:
        cf_token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
        cf_account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
        if not cf_token or not cf_account:
            print("cloudflare: CLOUDFLARE_API_TOKEN/ACCOUNT_ID not configured -- honest skip")
        else:
            worker_name = os.environ.get("CLOUDFLARE_WORKER_NAME", "supremeai-core-edge")
            pages_project = os.environ.get("CLOUDFLARE_PAGES_PROJECT", "supremeai-studio")
            try:
                cf = list_cloudflare_secret_names(default_fetcher, cf_token, cf_account, worker_name, pages_project)
                print(f"cloudflare secret names (worker={worker_name}): {len(cf['worker'])} -> {cf['worker']}")
                print(f"cloudflare env-var names (pages={pages_project}): {len(cf['pages'])} -> {cf['pages']}")
            except Exception as exc:  # noqa: BLE001 -- দৃশ্যমানতা-টুল, কখনো CI ব্যর্থ নয়
                print(f"::warning::cloudflare inventory unavailable ({type(exc).__name__}: {exc})")

    if "vercel" in wanted:
        v_token = os.environ.get("VERCEL_TOKEN", "")
        v_project = os.environ.get("VERCEL_PROJECT_ID", "")
        if not v_token or not v_project:
            print("vercel: VERCEL_TOKEN/PROJECT_ID not configured -- honest skip (optional platform)")
        else:
            try:
                vc = list_vercel_secret_names(default_fetcher, v_token, v_project, os.environ.get("VERCEL_TEAM_ID") or None)
                print(f"vercel env-var names: {len(vc)} -> {vc}")
            except Exception as exc:  # noqa: BLE001
                print(f"::warning::vercel inventory unavailable ({type(exc).__name__}: {exc})")

    if "supabase" in wanted:
        sb_token = os.environ.get("SUPABASE_ACCESS_TOKEN", "")
        sb_ref = os.environ.get("SUPABASE_PROJECT_REF", "")
        if not sb_token or not sb_ref:
            print("supabase: SUPABASE_ACCESS_TOKEN/PROJECT_REF not configured -- honest skip")
        else:
            try:
                sb = list_supabase_secret_names(default_fetcher, sb_token, sb_ref)
                print(f"supabase edge secret names: {len(sb)} -> {sb}")
            except Exception as exc:  # noqa: BLE001
                print(f"::warning::supabase inventory unavailable ({type(exc).__name__}: {exc})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--environment", default=os.environ.get("INFISICAL_ENVIRONMENT", "prod"))
    parser.add_argument(
        "--max-raw-count", type=int, default=None,
        help="Warn (never fail) when rawCount exceeds this ratchet -- tune after the #1167 inventory pass.",
    )
    parser.add_argument(
        "--platforms", default="infisical",
        help="Comma list from {all, infisical, cloudflare, vercel, supabase} (#1423 names-only inventory).",
    )
    args = parser.parse_args()
    if args.self_test:
        return self_test()

    wanted = [p.strip().lower() for p in args.platforms.split(",") if p.strip()]
    if wanted and wanted != ["infisical"]:
        # বাংলা (#1423): প্ল্যাটফর্ম-ইনভেন্টরি চালু থাকলে সেটাও চালাও (Infisical প্যারিটি সাথে/ছাড়া)।
        if "infisical" not in wanted:
            _run_platform_inventory(wanted)
            return 0
    elif wanted == ["infisical"]:
        pass  # আগের একক-প্ল্যাটফর্ম আচরণ — নিচের Infisical প্রবাহ

    if "infisical" in wanted or not wanted:
        client_id = os.environ.get("INFISICAL_CLIENT_ID", "")
        client_secret = os.environ.get("INFISICAL_CLIENT_SECRET", "")
        project_id = os.environ.get("INFISICAL_PROJECT_ID", "")
        if not client_id or not client_secret or not project_id:
            print("check_secret_parity: INFISICAL_CLIENT_ID/CLIENT_SECRET/PROJECT_ID not configured -- honest skip")
        else:
            try:
                result = check_parity(default_fetcher, client_id, client_secret, project_id, args.environment)
            except Exception as exc:  # noqa: BLE001 -- never fail CI for a known vendor-bug visibility check
                result = None
                print(f"::warning::check_secret_parity: could not verify parity ({exc}) -- not failing CI (issue #434 context)")
            if result is not None:
                print(f"Infisical secret parity: raw={result['rawCount']} standard={result['standardCount']}")
                if not result["parity"]:
                    print(
                        f"::warning::Infisical raw/standard path parity drift -- "
                        f"{len(result['onlyInRaw'])} key(s) only in raw, {len(result['onlyInStandard'])} only in standard "
                        f"(raw path is authoritative per issue #434; review drift for stale/duplicate secrets per issue #1167)"
                    )
                if args.max_raw_count is not None and result["rawCount"] > args.max_raw_count:
                    print(
                        f"::warning::Infisical raw secret count {result['rawCount']} exceeds the expected ratchet "
                        f"{args.max_raw_count} -- review for stale/duplicate/unused secrets (issue #1167)"
                    )

    _run_platform_inventory([p for p in wanted if p != "infisical"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
