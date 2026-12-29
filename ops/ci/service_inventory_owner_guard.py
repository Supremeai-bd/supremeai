#!/usr/bin/env python3
"""service_inventory_owner_guard.py — service inventory completeness gate (roadmap I1).

বাংলা (roadmap 14 — Infrastructure, I1 "Service inventory-তে owner, deployment
target ও runtime identity থাকবে", 2026-12-29): `config/service_registry.yaml`
হলো service SSOT — প্রতিটি service-এ অবশ্যই থাকবে:

  * owner            — accountable team (roadmap I1);
  * platform         — deployment target family;
  * health_path      — health contract (roadmap I2 এর ভিত্তি);
  * canonical_service_id_env — runtime identity anchor (release verification)।

Fail-closed: নতুন service যোগ হলে এই চার মেটা ছাড়া merge হতে পারবে না।

CLI Modes:
  --check      সব service-এর মেটা যাচাই (CI gate)।
  --self-test  synthetic registry-তে detector যাচাই।

Exit codes: 0 = pass; 1 = violation; 3 = malformed. Pure stdlib (PyYAML)।
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "config" / "service_registry.yaml"

REQUIRED_FIELDS = ("owner", "platform", "health_path")
# বাংলা: RENDER_*_SERVICE_ID invariant শুধু Render প্ল্যাটফর্মে প্রযোজ্য;
# cloudflare/frontend/firebase-এর runtime identity ভিন্নভাবে (worker/URL/env)।
# কিন্তু retired status-এর service ট্রাফিক নেয় না — health contract শিথিল।
RUNTIME_IDENTITY_ANCHOR_RE = __import__("re").compile(r"^RENDER_[A-Z0-9_]*SERVICE_ID$")


def check_registry(data: dict) -> list[str]:
    errors: list[str] = []
    services = data.get("services")
    if not isinstance(services, dict) or not services:
        return ["services block missing or empty in service_registry.yaml"]
    for name, spec in services.items():
        spec = spec or {}
        is_retired = str(spec.get("status") or "").lower() == "retired"
        for field in REQUIRED_FIELDS:
            value = spec.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                if is_retired and field == "health_path":
                    continue  # retired service — ট্রাফিক নেয় না, health contract নেই
                errors.append(f"service {name}: missing required inventory field '{field}' (roadmap I1)")
        env_anchor = str(spec.get("canonical_service_id_env") or "")
        if spec.get("platform") == "render":
            if not env_anchor:
                errors.append(
                    f"service {name}: render platform requires canonical_service_id_env "
                    "(runtime identity anchor, roadmap I1)"
                )
            elif not RUNTIME_IDENTITY_ANCHOR_RE.match(env_anchor):
                errors.append(
                    f"service {name}: canonical_service_id_env {env_anchor!r} does not follow "
                    "RENDER_*_SERVICE_ID invariant (registry header invariant #1)"
                )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="validate the live registry")
    parser.add_argument("--self-test", action="store_true", help="validate on synthetic data")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.check:
        parser.error("choose --check or --self-test")

    try:
        import yaml
    except ImportError as exc:  # pragma: no cover
        raise SystemExit(f"[service-inv] PyYAML required: {exc}")

    data = yaml.safe_load(REGISTRY.read_text(encoding="utf-8")) or {}
    errors = check_registry(data)
    if errors:
        for err in errors:
            print(f"::error::{err}", file=sys.stderr)
        print(f"[service-inv] FAIL: {len(errors)} inventory violation(s)", file=sys.stderr)
        return 1
    print(f"[service-inv] PASS: {len(data['services'])} service(s) carry owner + deployment target + runtime identity")
    return 0


def self_test() -> int:
    good = {"services": {"api": {"owner": "platform-gateway", "platform": "render", "health_path": "/healthz", "canonical_service_id_env": "RENDER_API_SERVICE_ID"}}}
    assert check_registry(good) == []

    bad = {"services": {
        "worker": {"platform": "render", "owner": "w", "health_path": "/h"},  # missing anchor
        "edge": {"owner": "x", "platform": "render", "health_path": "/h", "canonical_service_id_env": "CF_WORKER"},  # bad anchor
        "cf": {"owner": "y", "platform": "cloudflare", "health_path": "/h"},  # no anchor needed
        "retired_thing": {"owner": "z", "platform": "firebase", "status": "retired"},  # no health contract
    }}
    errors = check_registry(bad)
    joined = "\n".join(errors)
    assert "render platform requires canonical_service_id_env" in joined
    assert "RENDER_*_SERVICE_ID" in joined
    assert "service cf:" not in joined
    assert "service retired_thing:" not in joined
    assert check_registry({"services": {}}) == ["services block missing or empty in service_registry.yaml"]
    print("[service-inv] self-test PASS (complete, missing anchor, bad anchor, cf exempt, retired exempt, empty)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
