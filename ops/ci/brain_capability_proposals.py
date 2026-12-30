"""Brain capability proposals CLI — scout প্রস্তাব করে, admin সিদ্ধান্ত নেয়।

বাংলা (permission flow): propose = scout recommendations থেকে pending
proposals তৈরি (brain নিজে সিদ্ধান্ত নেয় কী দরকার); list/approve/reject
= admin dashboard/CLI-এর সিদ্ধান্ত; install-approved = approved গুলো
staging manifest-এ register করে (external code execute হয় না)।
Gateway dashboard একই store পড়ে: /api/admin/capability-proposals।
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_REPO_ROOT), str(_REPO_ROOT / "apps")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from ops.ci import brain_capability_scout as scout
except ImportError:  # script-mode (ops/ci cwd)
    import brain_capability_scout as scout  # type: ignore[no-redef]

from core.self_evolution import capability_onboarding as onb


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _load_catalog(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _resolve_id(rows: list[dict], prefix: str) -> dict:
    exact = [r for r in rows if r.get("id") == prefix]
    if exact:
        return exact[0]
    hits = [r for r in rows if str(r.get("id") or "").startswith(prefix)]
    if len(hits) == 1:
        return hits[0]
    raise SystemExit(f"proposal id '{prefix}' ambiguous/not found ({len(hits)} matches)")


def _print_rows(rows: list[dict]) -> None:
    if not rows:
        print("কোনো proposal নেই।")
        return
    for r in rows:
        safe = "✅ eligible" if (r.get("safety") or {}).get("eligible") else \
            "⛔ blocked: " + "; ".join((r.get("safety") or {}).get("blockers") or [])
        inst = f" · installed {r['installed_at']}" if r.get("installed_at") else ""
        print(f"- {r['id']} [{r.get('status')}] {r.get('name')} (score {r.get('score')}) "
              f"needs={','.join(r.get('matched_needs') or [])} · {safe}{inst}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--store", default=onb.store_path())
    ap.add_argument("--staging", default=onb.staging_path())
    ap.add_argument("--catalog", default="config/brain_capability_catalog.json")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_prop = sub.add_parser("propose", help="scout recommendations থেকে pending proposals")
    p_prop.add_argument("--report", default=None)
    p_prop.add_argument("--shadow", default=None)
    p_prop.add_argument("--compare", default=None)
    p_prop.add_argument("--top", type=int, default=3)

    p_list = sub.add_parser("list", help="proposals দেখাও (admin dashboard-এর CLI প্রতিরূপ)")
    p_list.add_argument("--status", default=None)

    for name in ("approve", "reject"):
        p_dec = sub.add_parser(name, help=f"proposal {name} করো (admin)")
        p_dec.add_argument("proposal_id")
        p_dec.add_argument("--by", required=True, help="approver email/id (audit)")
        p_dec.add_argument("--override-reason", default=None,
                           help="safety-blocked approve-এর জন্য বাধ্যতামূলক কারণ")

    sub.add_parser("install-approved", help="approved → staging manifest-এ register")
    args = ap.parse_args(argv)

    if args.cmd == "propose":
        catalog = _load_catalog(args.catalog)
        rep = scout.build_report(catalog, scout._load_json(args.report),
                                 scout._load_json(args.shadow), scout._load_json(args.compare),
                                 top=args.top)
        rows = onb.load_store(args.store)
        new = onb.make_proposals(rep["recommendations"], catalog, rows, _now())
        rows += new
        onb.save_store(args.store, rows)
        print(f"{len(new)} new proposal(s) created (pending admin approval):")
        _print_rows(new)
        return 0

    if args.cmd == "list":
        rows = onb.load_store(args.store)
        if args.status:
            rows = [r for r in rows if r.get("status") == args.status]
        _print_rows(rows)
        return 0

    if args.cmd in ("approve", "reject"):
        rows = onb.load_store(args.store)
        target = _resolve_id(rows, args.proposal_id)
        try:
            onb.decide(rows, target["id"], args.cmd == "approve", args.by,
                       override_reason=args.override_reason, now=_now())
        except ValueError as exc:
            raise SystemExit(str(exc))
        onb.save_store(args.store, rows)
        print(f"{target['id']} → {target['status']} by {args.by}")
        return 0

    if args.cmd == "install-approved":
        rows = onb.load_store(args.store)
        staging = onb.load_staging(args.staging)
        result = onb.apply_installs(rows, staging, _now())
        onb.save_store(args.store, rows)
        onb.save_staging(args.staging, staging)
        print(f"installed={result['installed']} skipped_ineligible={result['skipped_ineligible']} "
              f"→ {args.staging}")
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
