#!/usr/bin/env python3
"""check_render_config_drift.py — render.yaml (IaC) ↔ live Render config drift gate (#1045).

Mission (issue #1045):
    render.yaml claimed `healthCheckPath: /healthz` while the LIVE Render service
    was manually changed to `/readyz` — nobody noticed because the CI
    sync-deployment-config-check job only validates the URL SSOT
    (config/service_registry.yaml → derived files), never Render service fields.
    "Infrastructure as Code" was false: rebuilding from render.yaml yields a
    different system than the one running. This gate closes that asymmetry.

Behavior contract (#1045):
    1. Parses render.yaml services (type, name, branch, autoDeploy, plan, region,
       healthCheckPath, dockerfilePath, rootDir when declared).
    2. Reads the LIVE service list from the Render API (GET /v1/services with
       RENDER_API_KEY from the environment — zero extra dependencies, urllib only)
       and matches services BY NAME.
    3. Compares field-by-field (bool normalization: render.yaml false ↔ live "no").
       Any mismatch is drift → exit 1 with a field-level report.
    4. Honest degradation, never a fabricated PASS (#1760 pattern): without
       RENDER_API_KEY, or when a render.yaml service is not visible to that key
       (different Render account/ownerId), the gate exits 0 with a skip-with-
       evidence note naming exactly what could not be compared. A service that IS
       visible always gets a full comparison.

Usage:
    python ops/ci/check_render_config_drift.py            # CI/roster mode
    python ops/ci/check_render_config_drift.py --self-test # hermetic (offline)

Exit codes: 0 = pass / honest skip · 1 = drift · 2 = usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import urllib.request
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        with contextlib.suppress(Exception):
            _stream.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parents[2]
RENDER_YAML = REPO_ROOT / "render.yaml"
GUARD_TAG = "[render-config-drift]"
RENDER_API = "https://api.render.com/v1/services"

EXIT_PASS = 0
EXIT_DRIFT = 1
EXIT_USAGE = 2

# render.yaml field → (live serviceDetail path, live top-level path) and the
# normalizer used before comparing (None = raw equality).
# বাংলা মন্তব্য: লাইভ API-তে ফিল্ড-অবস্থান যাচাইকৃত (2026-12-31, আসল রেসপন্স দিয়ে) —
# healthCheckPath/plan/region → serviceDetails-এ; rootDir → top-level service-এ;
# dockerfilePath → docker রানটাইমে serviceDetails.envSpecificDetails-এ (native
# node-এ থাকেই না)। আগে dockerfilePath/rootDir দুটোই ভুল পথে পড়ে প্রতিটি মিলে-যাওয়া
# সার্ভিসে ভুয়া live=None DRIFT হতো।
FIELD_MAP = {
    "healthCheckPath": ("healthCheckPath", None),
    "dockerfilePath": ("envSpecificDetails.dockerfilePath", None),
    "rootDir": (None, "rootDir"),
    "plan": ("plan", None),
    "region": ("region", None),
    "branch": (None, "branch"),
    "autoDeploy": (None, "autoDeploy"),  # False ↔ "no" (see _norm_autodeploy)
    # বাংলা মন্তব্য: 'type' তুলনা করা হয় না — render.yaml-এর "web" Render-এর
    # "web_service"-এ ম্যাপ হয় blueprint convention-এ; raw compare সবসময় FP দিত।
}


def _norm_autodeploy(v):
    # বাংলা মন্তব্য: render.yaml-এ bool (false), Render API-তে "no"/"yes" — normalize।
    if isinstance(v, bool):
        return "no" if not v else "yes"
    return str(v).strip().lower()


def _norm_plain(v):
    return None if v is None else str(v).strip()


def parse_render_yaml(path: Path) -> list[dict]:
    """Extract the service declarations from render.yaml (stdlib-only parser)."""
    import yaml  # CI installs PyYAML; ImportError surfaces as usage error upstream

    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    services = doc.get("services") or []
    if not isinstance(services, list):
        raise ValueError("render.yaml malformed: 'services' must be a list")
    return [s for s in services if isinstance(s, dict) and s.get("name")]


def fetch_live_services(api_key: str) -> list[dict]:
    """GET /v1/services with the account token (urllib, fail-honest upstream)."""
    req = urllib.request.Request(
        RENDER_API, headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
        return json.loads(resp.read().decode("utf-8"))


def compare_service(declared: dict, live: dict) -> list[dict]:
    """Field-level compare of one declared service vs its live twin."""
    details = live.get("serviceDetails") or {}
    drift: list[dict] = []

    def _detail_lookup(path: str):
        # বাংলা মন্তব্য: dotted পথ (envSpecificDetails.dockerfilePath) ধরে ধাপে ধাপে নামা।
        node = details
        for part in path.split("."):
            if not isinstance(node, dict):
                return None
            node = node.get(part)
        return node

    for field, (detail_key, top_key) in FIELD_MAP.items():
        if field not in declared:
            continue  # undeclared fields are out of IaC scope, never drift
        want = declared.get(field)
        got = _detail_lookup(detail_key) if detail_key else live.get(top_key)
        norm = _norm_autodeploy if field == "autoDeploy" else _norm_plain
        if norm(want) != norm(got):
            drift.append({"service": declared.get("name"), "field": field,
                          "render_yaml": want, "live": got})
    return drift


_MULTI_ACCOUNT_KEY_ENVS = (
    "RENDER_API_KEY",
    "RENDER_API_KEY_1",
    "RENDER_API_KEY_2",
    "RENDER_API_KEY_3",
    "RENDER_API_KEY_4",
    "RENDER_API_KEY_5",
    "RENDER_API_KEY_6",
    # বাংলা মন্তব্য: RENDER_API_KEY_7 আগে বাদ পড়েছিল — supremeai-browser-live
    # (K7 অ্যাকাউন্টের একমাত্র সার্ভিস) কখনোই দৃশ্যমান হতো না, "not visible to
    # this RENDER_API_KEY" নোটে নীরবে skip হয়ে আসল browser-drift লুকিয়ে যেত।
    "RENDER_API_KEY_7",
    "RENDER_API_KEY_PAYKARI",
    "RENDER_API_PAYKARI",
)


def _collect_api_keys(primary_key: str | None) -> list[str]:
    """Deduplicate primary key plus any configured multi-account Render API keys (P1-4)."""
    if primary_key is None:
        return []
    keys: list[str] = []
    if primary_key.strip():
        keys.append(primary_key.strip())
    for env_name in _MULTI_ACCOUNT_KEY_ENVS:
        val = os.environ.get(env_name, "").strip()
        if val and val not in keys:
            keys.append(val)
    return keys


def check_pair_symmetry(registry_path: Path) -> list[dict]:
    """Verify Blue and Green slots in each blue_green_pair share identical dockerfile & health_path."""
    if not registry_path.is_file():
        return []
    import yaml

    data = yaml.safe_load(registry_path.read_text(encoding="utf-8")) or {}
    services = data.get("services") or {}
    pairs: dict[str, dict[str, dict]] = {}
    for name, spec in services.items():
        if not isinstance(spec, dict):
            continue
        pair = spec.get("blue_green_pair")
        slot = spec.get("slot")
        if pair and slot in ("blue", "green"):
            pairs.setdefault(str(pair), {})[str(slot)] = {"_key": name, **spec}

    drift: list[dict] = []
    for pair_name, slots in sorted(pairs.items()):
        blue, green = slots.get("blue"), slots.get("green")
        if not blue or not green:
            drift.append({
                "service": f"pair:{pair_name}",
                "field": "slot_completeness",
                "render_yaml": f"blue={'present' if blue else 'missing'}",
                "live": f"green={'present' if green else 'missing'}",
            })
            continue
        for field in ("dockerfile", "health_path", "readiness_path"):
            if blue.get(field) != green.get(field):
                drift.append({
                    "service": f"pair:{pair_name}",
                    "field": field,
                    "render_yaml": f"blue={blue.get(field)}",
                    "live": f"green={green.get(field)}",
                })
    return drift


def evaluate(repo_root: Path, api_key: str | None) -> tuple[int, list[dict], list[str]]:
    """Single decision tree. Returns (exit, drift, notes). Never raises."""
    notes: list[str] = []
    yaml_path = repo_root / "render.yaml"
    if not yaml_path.is_file():
        return EXIT_PASS, [], ["render.yaml absent in this tree — nothing to compare (skip with evidence)"]
    try:
        declared = parse_render_yaml(yaml_path)
    except Exception as exc:  # unreadable IaC is fail-closed, never a skip
        return EXIT_DRIFT, [{"service": "*", "field": "render.yaml", "render_yaml": None,
                             "live": f"unreadable: {exc}"}], notes
    api_keys = _collect_api_keys(api_key)
    if not api_keys:
        notes.append(
            "RENDER_API_KEY not set — live Render config comparison skipped with evidence "
            "(#1760 pattern: honest skip, never a fabricated PASS); IaC file parsed OK "
            f"({len(declared)} service(s))"
        )
        return EXIT_PASS, [], notes

    by_name: dict[str, dict] = {}
    any_reachable = False
    for key in api_keys:
        try:
            live_services = fetch_live_services(key)
            any_reachable = True
            for s in live_services:
                # বাংলা মন্তব্য: Render API আইটেম হয় {"service": {...}} wrapper আকারে আসে।
                # নাম বের করতে দুই আকৃতিই চেনা হলেও সংরক্ষণ করা হতো wrapped dict — ফলে
                # compare_service-এর live.get("serviceDetails")/top-level পাঠ সবসময়
                # None দিত, প্রতিটি মিলে-যাওয়া সার্ভিসেই ভুয়া "live=None" DRIFT। এখন
                # unwrap করে আসল service dict-ই জমে।
                svc = s.get("service") if isinstance(s.get("service"), dict) else s
                if not isinstance(svc, dict):
                    continue
                name = svc.get("name")
                if name and name not in by_name:
                    by_name[name] = svc
        except Exception as exc:
            notes.append(f"Render API unreachable for one account — skipped with evidence: {exc}")

    if not any_reachable:
        return EXIT_PASS, [], notes
    drift: list[dict] = []
    for svc in declared:
        live = by_name.get(svc.get("name"))
        if live is None:
            notes.append(
                f"service {svc.get('name')} not visible to this RENDER_API_KEY "
                "(different Render account/ownerId) — skipped with evidence, no comparison claimed"
            )
            continue
        drift.extend(compare_service(svc, live))
    drift.extend(check_pair_symmetry(repo_root / "config" / "service_registry.yaml"))
    return (EXIT_DRIFT, drift, notes) if drift else (EXIT_PASS, [], notes)


def _self_test() -> bool:
    print("[self-test] render config drift gate tests...")
    import tempfile
    # 1. bool normalization + field compare with a fixture live payload.
    # বাংলা মন্তব্য: fixture এখন আসল Render API-আকৃতিতে — dockerfilePath
    # serviceDetails.envSpecificDetails-এর ভেতরে, rootDir top-level।
    declared = {"name": "supremeai-api", "autoDeploy": False,
                "healthCheckPath": "/healthz", "plan": "free", "branch": "main",
                "dockerfilePath": "apps/gateway/Dockerfile"}
    live = {"type": "web_service", "name": "supremeai-api", "branch": "main",
            "autoDeploy": "no",
            "serviceDetails": {"healthCheckPath": "/readyz",
                               "envSpecificDetails": {"dockerfilePath": "apps/gateway/Dockerfile"},
                               "plan": "free", "region": "singapore"}}
    drift = compare_service(declared, live)
    assert [(d["field"], d["render_yaml"], d["live"]) for d in drift] == [  # nosec B101 - hermetic self-test sanity assert (no untrusted input)
        ("healthCheckPath", "/healthz", "/readyz")], drift
    print("  PASS | field compare: autoDeploy bool↔no normalized, healthCheckPath drift caught")
    # 2. Undeclared live-only fields (e.g. ipAllowList) are NOT drift.
    live2 = dict(live, serviceDetails=dict(live["serviceDetails"], ipAllowList=[{"cidrBlock": "0.0.0.0/0"}]))
    assert compare_service(declared, live2) == drift  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("  PASS | undeclared live-only fields never flag drift")
    # 3. Honest skip without RENDER_API_KEY.
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "render.yaml").write_text(
            "services:\n  - type: web\n    name: supremeai-api\n    healthCheckPath: /healthz\n",
            encoding="utf-8",
        )
        code, d2, notes = evaluate(root, None)
        assert code == EXIT_PASS and not d2 and any("RENDER_API_KEY not set" in n for n in notes)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        print("  PASS | no token -> honest skip with evidence, exit 0")
        # 4. Malformed IaC is fail-closed.
        (root / "render.yaml").write_text("services: [broken", encoding="utf-8")
        code, d3, _ = evaluate(root, None)
        assert code == EXIT_DRIFT and d3 and d3[0]["field"] == "render.yaml"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        print("  PASS | unreadable render.yaml -> fail-closed drift")
    print("[self-test] render config drift gate self-tests PASSED (4 test cases)!")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="render.yaml (IaC) ↔ live Render drift gate (#1045)")
    parser.add_argument("--self-test", action="store_true", help="hermetic self-test suite (offline)")
    parser.add_argument("--json", action="store_true", help="machine-readable report on stdout")
    args = parser.parse_args()
    if args.self_test:
        return EXIT_PASS if _self_test() else EXIT_DRIFT
    api_key = os.environ.get("RENDER_API_KEY")
    code, drift, notes = evaluate(REPO_ROOT, api_key)
    if args.json:
        print(json.dumps({"guard": "render_config_drift", "exit": code, "drift": drift,
                          "notes": notes}, indent=2, ensure_ascii=False))
    else:
        for n in notes:
            print(f"{GUARD_TAG} note | {n}")
        for d in drift:
            print(f"{GUARD_TAG} DRIFT | {d['service']} | {d['field']} | render.yaml={d['render_yaml']!r} "
                  f"live={d['live']!r}")
        if not drift and not notes:
            print(f"{GUARD_TAG} no drift: render.yaml matches the live Render config")
    if code == EXIT_DRIFT:
        print(f"{GUARD_TAG} ❌ IaC drift: align render.yaml with the live service (or flip the live "
              f"service via Render dashboard/render_manage deliberately) — one source of truth.",
              file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
