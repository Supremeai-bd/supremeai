#!/usr/bin/env python3
"""verify_route_scopes.py — API route auth-scope verification guard (#2473).

বাংলা: #2369 (Browser/Studio/Edge observability) ও #2371 (public/private split &
sync) উভয়েই "#2473 route scope verification" কে বাকি কাজ হিসেবে চিহ্নিত করেছে।
এই গার্ড নিশ্চিত করে যে প্রতিটি রেজিস্টার্ড API route-এর একটি স্পষ্ট auth scope
আছে এবং সংবেদনশীল prefix (admin/internal) কখনো `public` ঘোষিত হয় না — fail-closed।

এটি `free_route_policy_tool.py` দিয়ে গুলিয়ে ফেলা যাবে না: ওই টুল free web
engine-এর provider/credential approval নিয়ে কাজ করে; এই গার্ড API endpoint-এর
auth scope নিয়ে কাজ করে। আলাদা দুটি সত্যসত্যই।

SSOT হলো ``config/ci/route-scopes.json`` — একটি allow/deny নীতি যা প্রতিটি route
prefix-এর প্রয়োজনীয় scope ঘোষণা করে। গার্ড শুধু নীতির সঙ্গতি (consistency) যাচাই
করে; রানটাইমে FastAPI app ইম্পোর্ট না করাই ইচ্ছাকৃত (CI guards fastapi ছাড়াই চলে
এবং ভাঙা ``apps.core.agents`` চেইন থেকে মুক্ত)।

রুল:
  * প্রতিটি entry-তে ``prefix`` (/ দিয়ে শুরু) ও ``scope`` থাকতে হবে।
  * ``scope`` ∈ {public, user, agent, admin, internal}।
  * সংবেদনশীল prefix (admin/internal প্যাটার্ন) কখনো ``public`` হতে পারবে না।
  * prefix ডুপ্লিকেট থাকতে পারবে না।
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# root = scripts/ci/ -> repo root is three levels up
ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = ROOT / "config" / "ci" / "route-scopes.json"

ALLOWED_SCOPES = ("public", "user", "agent", "admin", "internal")

# Prefixes that must NEVER be declared public. Fail-closed: any entry matching
# one of these with scope "public" is a hard error.
SENSITIVE_PREFIXES = (
    "/admin-api/",
    "/api/admin/",
    "/admin/",
    "/internal/",
    "/debug/",
)


def _normalize_prefix(prefix: object) -> str:
    p = str(prefix or "").strip()
    if not p.startswith("/"):
        raise ValueError(f"prefix must start with '/': {prefix!r}")
    # collapse duplicate slashes and strip trailing slash (except root)
    parts = [seg for seg in p.split("/") if seg != ""]
    return "/" + "/".join(parts)


def classify_scope(prefix: str, scope: str) -> list[str]:
    """Validate a single (prefix, scope) entry; return a list of problems."""
    problems: list[str] = []
    if not isinstance(prefix, str) or not prefix.startswith("/"):
        problems.append(f"prefix must be a string starting with '/': {prefix!r}")
        return problems
    if scope not in ALLOWED_SCOPES:
        problems.append(
            f"scope {scope!r} for {prefix!r} not in allowed {ALLOWED_SCOPES}"
        )
        return problems
    norm = _normalize_prefix(prefix)
    if scope == "public" and any(norm.startswith(s) for s in SENSITIVE_PREFIXES):
        problems.append(
            f"sensitive prefix {norm!r} must not be declared public (scope={scope!r})"
        )
    return problems


def validate_manifest(manifest: object) -> list[str]:
    """Validate the whole manifest dict; empty list = OK."""
    if not isinstance(manifest, dict):
        return ["manifest root must be a JSON object"]
    routes = manifest.get("routes")
    if not isinstance(routes, list) or not routes:
        return ["manifest must contain a non-empty 'routes' list"]
    problems: list[str] = []
    seen: set[str] = set()
    for idx, entry in enumerate(routes):
        if not isinstance(entry, dict):
            problems.append(f"routes[{idx}] must be an object")
            continue
        prefix = entry.get("prefix")
        scope = entry.get("scope")
        if prefix is None or scope is None:
            problems.append(f"routes[{idx}] requires both 'prefix' and 'scope'")
            continue
        try:
            norm = _normalize_prefix(prefix)
        except ValueError as exc:
            problems.append(f"routes[{idx}]: {exc}")
            continue
        problems.extend(classify_scope(norm, scope))
        if norm in seen:
            problems.append(f"duplicate prefix: {norm!r}")
        seen.add(norm)
    return problems


def verify(manifest_path: Path = MANIFEST_PATH) -> list[str]:
    """Load + validate the manifest; empty list = all good."""
    path = Path(manifest_path)
    if not path.is_file():
        return [f"route-scopes manifest not found: {path}"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return [f"could not read route-scopes manifest: {exc}"]
    return validate_manifest(data)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Verify API route auth-scope policy (#2473).")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=MANIFEST_PATH,
        help="path to config/ci/route-scopes.json",
    )
    args = parser.parse_args(argv)
    errors = verify(args.manifest)
    if errors:
        for err in errors:
            print(f"route-scope ERROR: {err}", file=sys.stderr)
        return 1
    print("route-scope policy OK", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
