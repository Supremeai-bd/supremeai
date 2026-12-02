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

Env (না থাকলে honest skip, exit 0):
    INFISICAL_CLIENT_ID, INFISICAL_CLIENT_SECRET, INFISICAL_PROJECT_ID
    INFISICAL_ENVIRONMENT (default: prod)

Usage:
    python scripts/ci/check_secret_parity.py --self-test
    python scripts/ci/check_secret_parity.py [--max-raw-count N]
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
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

# (method, url, headers, body) -> (status, raw_bytes). Injectable for --self-test
# and for tests/ci/test_check_secret_parity.py -- no real network in tests.
Fetcher = Callable[[str, str, dict[str, str] | None, bytes | None], tuple[int, bytes]]


def default_fetcher(method: str, url: str, headers: dict[str, str] | None, body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 (fixed https host)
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
    assert result["rawCount"] == 3, result
    assert result["standardCount"] == 1, result
    assert result["onlyInRaw"] == ["B", "C"], result
    assert result["onlyInStandard"] == [], result
    assert result["parity"] is False, result
    assert any("universal-auth/login" in u for _, u in calls), "auth must be attempted"
    assert any("/api/v1/workspace" in u for _, u in calls), "slug must resolve via workspace lookup"

    # UUID project id skips the workspace-lookup round trip entirely.
    calls.clear()
    check_parity(fake_fetcher, "cid", "csecret", "0a1b2c3d-0000-0000-0000-000000000000", "prod")
    assert not any("/api/v1/workspace" in u for _, u in calls), "a UUID project id must not trigger a workspace lookup"

    print("SELF-TEST OK")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--environment", default=os.environ.get("INFISICAL_ENVIRONMENT", "prod"))
    parser.add_argument(
        "--max-raw-count", type=int, default=None,
        help="Warn (never fail) when rawCount exceeds this ratchet -- tune after the #1167 inventory pass.",
    )
    args = parser.parse_args()
    if args.self_test:
        return self_test()

    client_id = os.environ.get("INFISICAL_CLIENT_ID", "")
    client_secret = os.environ.get("INFISICAL_CLIENT_SECRET", "")
    project_id = os.environ.get("INFISICAL_PROJECT_ID", "")
    if not client_id or not client_secret or not project_id:
        print("check_secret_parity: INFISICAL_CLIENT_ID/CLIENT_SECRET/PROJECT_ID not configured -- honest skip")
        return 0

    try:
        result = check_parity(default_fetcher, client_id, client_secret, project_id, args.environment)
    except Exception as exc:  # noqa: BLE001 -- never fail CI for a known vendor-bug visibility check
        print(f"::warning::check_secret_parity: could not verify parity ({exc}) -- not failing CI (issue #434 context)")
        return 0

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
    return 0


if __name__ == "__main__":
    sys.exit(main())
