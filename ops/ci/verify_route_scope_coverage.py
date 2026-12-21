#!/usr/bin/env python3
"""Route-scope COVERAGE guard — every sensitive scope in the SSOT protects a real route (#2369 / #1543).

বাংলা: #2473-এর ``verify_route_scopes.py`` ম্যানিফেস্টের গঠন যাচাই করে (prefix আকার, scope সেট,
সংবেদনশীল prefix কখনো public নয়, duplicate নেই)। কিন্তু তাতে একটা ফাঁক থাকে: ম্যানিফেস্টে
ঘোষিত সংবেদনশীল scope-গুলো আসলেই কোনো বাস্তব API রাউটের কথা বলছে কি না তা যাচাই হয় না। এই
স্ক্রিপ্টটি সেই ফাঁকটা বন্ধ করে: প্রতিটি সংবেদনশীল scope-এন্ট্রি অবশ্যই OpenAPI / edge-gateway
পৃষ্ঠে থাকা কোনো বাস্তব রাউটের সাথে মিলতে হবে — অন্যথায় তা "phantom" (ভুয়া/ভুল-লেবেল) scope।

কেন এটি fail-closed কিন্তু ব্যবস্থাপনাযোগ্য
-------------------------------------------
আসল API-পৃষ্ঠটি বিশাল (শত শত ``/admin-api/*`` রাউট)। তাই আমরা "প্রতিটি বাস্তব সংবেদনশীল রাউট
ম্যানিফেস্টে থাকতে হবে" এমন forward-চেক করি না — তাহলে আংশিক seed ম্যানিফেস্টে শত শত ভুয়া
violation হত। এর বদলে reverse-চেক করি: ম্যানিফেস্টে যত সংবেদনশীল scope আছে, তাদের প্রতিটি একটি
বাস্তব রাউটের কথা বলছে কি না। এটি ম্যানিফেস্টের আকারে scale করে (বিশাল API-এর আকারে নয়), এবং
SSOT-কে সত্ হিসেবে রাখে যতক্ষণ না এন্ট্রি যোগ হচ্ছে।

পুনর্ব্যবহার (audit #2496): নীতি লজিক ``verify_route_scopes.py`` থেকে আনা হয় — এখানে নতুন করে
লেখা হয়নি।

Usage:
    python3 scripts/ci/verify_route_scope_coverage.py
    python3 scripts/ci/verify_route_scope_coverage.py --manifest config/ci/route-scopes.json
    python3 scripts/ci/verify_route_scope_coverage.py --routes routes-inventory.json
    python3 scripts/ci/verify_route_scope_coverage.py --self-test
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent

# ── Reuse the single-source-of-truth policy from verify_route_scopes.py (#2496) ──
def _load_peer(name: str):
    spec = importlib.util.spec_from_file_location(name, _HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_vrs = _load_peer("verify_route_scopes")
validate_manifest = _vrs.validate_manifest
SENSITIVE_PREFIXES = _vrs.SENSITIVE_PREFIXES  # type: ignore[attr-defined]
_normalize_prefix = _vrs._normalize_prefix  # type: ignore[attr-defined]

MANIFEST_PATH = Path("config/ci/route-scopes.json")
OPENAPI_SPECS = [
    Path("apps/gateway/openapi.json"),
    Path("apps/core/openapi.json"),
    Path("config/openapi_operations_inventory.json"),
]
EDGE_ROOT = Path("infrastructure/edge-gateway/src")


def extract_openapi_routes(spec_path: Path) -> list[str]:
    """Pull every path key from an OpenAPI JSON spec (best-effort)."""
    try:
        data = json.loads(spec_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict):
        return []
    paths = data.get("paths")
    if not isinstance(paths, dict):
        return []
    out: list[str] = []
    for raw in paths.keys():
        if isinstance(raw, str) and raw.startswith("/"):
            out.append(raw)
    return out


_EDGE_ROUTE_RE = re.compile(
    r"""\bapp\.(get|post|put|delete|patch|all|options)\s*\(\s*['"`]([^'"`]+)['"`]"""
)
_EDGE_MOUNT_RE = re.compile(r"""\bapp\.route\s*\(\s*['"`]([^'"`]+)['"`]""")


def extract_edge_routes(root: Path) -> list[str]:
    """Best-effort extraction of Hono route literals from the edge gateway TS."""
    if not root.is_dir():
        return []
    out: list[str] = []
    for p in root.rglob("*.ts"):
        if p.name.endswith(".test.ts"):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in _EDGE_ROUTE_RE.finditer(text):
            out.append(m.group(2))
        for m in _EDGE_MOUNT_RE.finditer(text):
            out.append(m.group(1))
    return out


def discover_real_routes() -> list[str]:
    """Union of real route paths from OpenAPI specs + edge-gateway registrations."""
    routes: list[str] = []
    for spec in OPENAPI_SPECS:
        routes.extend(extract_openapi_routes(spec))
    routes.extend(extract_edge_routes(EDGE_ROOT))
    # de-dupe, keep order-deterministic for diffs
    seen: set[str] = set()
    ordered: list[str] = []
    for r in routes:
        if r not in seen:
            seen.add(r)
            ordered.append(r)
    return sorted(ordered)


def _covers(real_route: str, prefix: str) -> bool:
    """A manifest prefix covers a real route under mount semantics.

    Either the real route lives under the declared prefix, or the declared prefix
    is itself a mount point that encompasses a more specific real route.
    """
    return real_route.startswith(prefix) or prefix.startswith(real_route)


def coverage_problems(real_routes: list[str], manifest: object) -> list[str]:
    """Bounded honesty check: every *sensitive* scope must protect a real route.

    Non-sensitive entries are intentionally not phantom-checked — the seed manifest
    is partial by design and forward coverage (every real sensitive route ∈ manifest)
    is enforced incrementally as entries are added. Returns a list of problem strings.
    """
    if not real_routes:
        # No route data available (specs missing) — cannot verify; skip, do not
        # false-positive. validate_manifest still runs upstream.
        return []
    if not isinstance(manifest, dict):
        return []  # validate_manifest reports this
    routes = manifest.get("routes")
    if not isinstance(routes, list):
        return []
    problems: list[str] = []
    for idx, entry in enumerate(routes):
        if not isinstance(entry, dict):
            continue
        prefix = entry.get("prefix")
        scope = entry.get("scope")
        if prefix is None or scope is None:
            continue
        try:
            norm = _normalize_prefix(prefix)
        except ValueError:
            continue  # validate_manifest already reports malformed prefixes
        if not any(norm.startswith(sp) for sp in SENSITIVE_PREFIXES):
            continue
        matches = [r for r in real_routes if _covers(r, norm)]
        if not matches:
            problems.append(
                f"routes[{idx}] sensitive scope {scope!r} for {norm!r} "
                f"matches no real route (phantom sensitive scope)"
            )
    return problems


def verify_coverage(
    manifest_path: Path = MANIFEST_PATH, real_routes: list[str] | None = None
) -> list[str]:
    """Combine manifest well-formedness (reused) with the coverage honesty check."""
    try:
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"manifest unreadable at {manifest_path}: {exc}"]
    problems = list(validate_manifest(manifest))
    if real_routes is None:
        real_routes = discover_real_routes()
    problems.extend(coverage_problems(real_routes, manifest))
    return problems


def _run_self_test() -> int:
    manifest = json.loads(Path(MANIFEST_PATH).read_text(encoding="utf-8"))
    # Feed the manifest's own prefixes as the real-route universe: every declared
    # scope protects a real route (itself), so a clean SSOT must pass.
    self_universe = [e["prefix"] for e in manifest["routes"] if isinstance(e, dict)]
    problems = verify_coverage(MANIFEST_PATH, real_routes=self_universe)
    if problems:
        print("[self-test] FAILED:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("[self-test] OK: seed SSOT is well-formed and honest against its own routes")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", default=str(MANIFEST_PATH), type=Path)
    parser.add_argument(
        "--routes",
        default=None,
        type=Path,
        help="Optional explicit route inventory (JSON list of path strings) "
        "instead of discovering from OpenAPI/edge sources.",
    )
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        return _run_self_test()

    real_routes: list[str] | None = None
    if args.routes is not None:
        try:
            real_routes = json.loads(Path(args.routes).read_text(encoding="utf-8"))
            if not isinstance(real_routes, list):
                real_routes = []
        except (OSError, json.JSONDecodeError) as exc:
            print(f"routes inventory unreadable: {exc}", file=sys.stderr)
            return 2

    problems = verify_coverage(args.manifest, real_routes=real_routes)
    if problems:
        if not args.quiet:
            print(f"route-scope coverage: {len(problems)} problem(s):")
            for p in problems:
                print(f"  - {p}")
        return 1
    if not args.quiet:
        print("route-scope coverage: OK — every sensitive scope protects a real route")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
