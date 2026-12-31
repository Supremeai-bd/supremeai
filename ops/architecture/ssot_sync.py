#!/usr/bin/env python3
"""Architecture SSOT sync engine — guardian-গ্রাফ → Supabase durable + Redis cache (issue #3170 Phase 1).

বাংলা সারসংক্ষেপ:
    Durable SSOT = Supabase `architecture_ssot` টেবিল; Redis (Upstash REST) = ফাস্ট রিড-ক্যাশ।
    উৎস **স্বয়ংক্রিয়** — বিদ্যমান guardian-গ্রাফ (`ops.ci.architecture_gap_guardian`) থেকেই সারি
    তৈরি হয় (হাতে-লেখা এন্ট্রি কখনোই নয়), তাই কোডবেসের সাথে stale হওয়ার সুযোগ নেই।

Fail-closed চুক্তি:
    * `--write`-এ Supabase credentials (SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY) না থাকলে
      exit 2 — নীরব স্কিপ নয়।
    * upsert **শুধু sync-কলাম** পাঠায় (module_id..links_out_count, synced_at) — অ্যাডমিন-ক্যাপশন
      কলাম (status/approved_*/note) কখনো ওভাররাইট হয় না; merge-duplicates শুধু পাঠানো কলামই বদলায়।
      (এটাই "অনুমোদন পুনঃsync-এ হারায় না" নিশ্চয়তা।)
    * Redis ক্যাশ rebuild best-effort — ব্যর্থ হলে warning, exit লাল নয় (ক্যাশ ছোঁড়া-সম্পদ; durable
      উৎস Supabase; পরের sync আবার বানাবে)।

Usage:
    python ops/architecture/ssot_sync.py --check          # ইঞ্জিন-স্বাস্থ্য: গ্রাফ→সারি তৈরি হয় (offline)
    python ops/architecture/ssot_sync.py --write          # Supabase upsert + Redis ক্যাশ rebuild
    python ops/architecture/ssot_sync.py --write --skip-cache
    python ops/architecture/ssot_sync.py --json          # সারি-সারাংশ JSON
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # বাংলা: repo-root — ops.ci.* প্যাকেজ-import স্ট্যান্ডঅলোন রানেও চলে।

from ops.ci.architecture_gap_guardian import (  # noqa: E402
    build_graph,
    compute_reachability,
    find_cycles,
)

#: বাংলা: Supabase টেবিল (migrations/20261231_architecture_ssot.sql — Phase-1 ডিজাইন হুবহু)।
TABLE = "architecture_ssot"
HISTORY_TABLE = "architecture_ssot_history"
#: বাংলা: adjacency JSONB-কলামে সর্বোচ্চ কত-টা লিংক পাঠানো হয় (payload-সাইজ বাঁধা)।
LINKS_CAP = 60
#: বাংলা: PostgREST ব্যাচ-আপসার্টে প্রতি রিকোয়েস্টে সর্বোচ্চ সারি।
UPSERT_CHUNK = 400
#: বাংলা: ক্যাশ-কী ও TTL (৭ দিন) — eviction/reset-ও ক্ষতিহীন (durable উৎস Supabase)।
CACHE_KEY = "supremeai:arch:ssot:v1"
CACHE_TTL_S = 7 * 24 * 3600
#: বাংলা: শুধু sync-কলাম — অ্যাডমিন-কলাম (status/approved_*/note) sync-পেলোডে **নেই**।
SYNC_COLUMNS = ("module_id", "area", "entrypoint", "in_cycle", "reachable",
                "links_out", "links_out_count", "synced_at")

GraphBuilder = Callable[[Path], Any]


def build_rows(root: Path = ROOT, graph_builder: GraphBuilder = build_graph,
               cycles_finder: Callable[[Any], list[list[str]]] = find_cycles,
               reacher: Callable[[Any], Any] = compute_reachability) -> list[dict]:
    """বাংলা: guardian-গ্রাফ (স্বয়ংক্রিয় স্ক্যান) → SSOT sync-সারি (admin-কলাম অন্তর্ভুক্ত নয়)।

    injectable graph_builder/reacher/cycles_finder — offline টেস্ট fake করতে পারে।"""
    report = reacher(graph_builder(root))
    in_cycle = {name for cycle in cycles_finder(report) for name in cycle}
    entrypoints = {str(name) for name in report.entrypoints_found}
    links: dict[str, list[str]] = {}
    for edge in report.edges:  # বাংলা: adjacency গুনে রাখি — A-to-Z linkage-ই মূল মান।
        links.setdefault(str(edge.src), []).append(str(edge.dst))
    rows: list[dict] = []
    for module_id in sorted(report.modules):
        out = sorted(set(links.get(module_id, [])))
        area = ".".join(module_id.split(".")[:2])  # বাংলা: শিকারি-গ্রুপ (ops.ci / apps.core)
        rows.append({
            "module_id": module_id,
            "area": area,
            "entrypoint": module_id in entrypoints,
            "in_cycle": module_id in in_cycle,
            "reachable": module_id in report.reachable,
            "links_out": out[:LINKS_CAP],
            "links_out_count": len(out),
        })
    return rows


def _post(key: str, endpoint: str, payload: Any, headers: dict[str, str]) -> Any:
    req = urllib.request.Request(  # nosec B310 - env-owned https URL (Supabase host) POST
        endpoint, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"apikey": key, "Authorization": f"Bearer {key}",
                 "Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=30) as res:
        body = res.read().decode()
    return json.loads(body) if body.strip() else None


def upsert_rows(rows: list[dict], url: str, key: str,
                poster: Callable[..., Any] = _post) -> dict:
    """বাংলা: শুধু sync-কলাম-সহ ব্যাচ merge-upsert (PostgREST, on_conflict=module_id)।

    অ্যাডমিন-ক্যাপশন কলাম পাঠানোই হয় না — তাই Approve/Request-change স্থায়ী।
    শেষ ব্যাচের পর একটি sync-ব্যাচ সারি history-তে (অডিট)।"""
    endpoint = f"{url.rstrip('/')}/rest/v1/{TABLE}?on_conflict=module_id"
    sent = 0
    for start in range(0, len(rows), UPSERT_CHUNK):
        chunk = rows[start:start + UPSERT_CHUNK]
        poster(key, endpoint, chunk, {"Prefer": "resolution=merge-duplicates,return=minimal"})
        sent += len(chunk)
    poster(key,
           f"{url.rstrip('/')}/rest/v1/{HISTORY_TABLE}",
           {"module_id": "__batch__", "action": "sync", "actor": "ssot_sync",
            "payload": {"modules": sent, "chunks": (len(rows) + UPSERT_CHUNK - 1) // UPSERT_CHUNK}},
           {"Prefer": "return=minimal"})
    return {"upserted": sent}


def fetch_statuses(url: str, key: str, *, fetcher: Callable[..., Any] | None = None) -> dict[str, str]:
    """বাংলা: module_id→status ম্যাপ (ক্যাশ-মার্জের জন্য; অ্যাডমিন-রায় এজেন্ট-ক্যাশেও দৃশ্যমান)।"""
    endpoint = f"{url.rstrip('/')}/rest/v1/{TABLE}?select=module_id,status&status=eq.approved&limit=1000"
    req = urllib.request.Request(endpoint, headers={"apikey": key, "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=30) as res:  # nosec B310 - env-owned https GET
        data = json.loads(res.read().decode() or "[]")
    return {row["module_id"]: row["status"] for row in data if isinstance(row, dict)}


def _rest_chain() -> list[tuple[str, str, str]]:
    # বাংলা: heartbeat-প্যাটার্ন — primary + ব্যাকআপ Upstash অ্যাকাউন্ট; যে-কোনো একটা বাঁচলেই হয়।
    chain = [("primary", "UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN")]
    chain += [(f"acc{i}", f"UPSTASH_REDIS_REST_URL_{i}", f"UPSTASH_REDIS_REST_TOKEN_{i}")
              for i in range(2, 6)]
    return [(label, os.environ.get(u, ""), os.environ.get(t, ""))
            for label, u, t in chain]


def rebuild_cache(rows: list[dict], statuses: dict[str, str], *, sha: str = "",
                  setter: Callable[..., Any] | None = None) -> str | None:
    """বাংলা: Redis ফাস্ট-ক্যাশ rebuild — best-effort (মূল উৎস Supabase; ক্যাশ নষ্ট হলে পরের sync-ই ফেরত দেবে)।"""
    payload = {
        "sha": sha,
        "modules": {
            row["module_id"]: {"area": row["area"], "entrypoint": row["entrypoint"],
                                "in_cycle": row["in_cycle"], "reachable": row["reachable"],
                                "links_out_count": row["links_out_count"],
                                "status": statuses.get(row["module_id"], "unapproved")}
            for row in rows
        },
    }
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    attempts = [(label, u, t) for label, u, t in _rest_chain() if u and t]
    if not attempts:
        print("::warning::Redis ক্যাশ স্কিপ — কোনো Upstash REST অ্যাকাউন্ট কনফিগারড নয় (durable SSOT তবু Supabase-এ)।",
              file=sys.stderr)
        return None
    for label, url, token in attempts:
        try:
            if setter is not None:  # বাংলা: offline টেস্ট-হুক।
                setter(url, token, [CACHE_KEY, body])
            else:
                _post(token, url, [CACHE_KEY, body, "EX", str(CACHE_TTL_S)], {})
            return label
        except Exception as exc:  # noqa: BLE001 — best-effort ক্যাশ; পরের চেষ্টা/sync
            print(f"::warning::Redis ক্যাশ-অ্যাকাউন্ট {label} ব্যর্থ ({type(exc).__name__}) — পরেরটি চেষ্টা হচ্ছে।",
                  file=sys.stderr)
    return None


def _credentials() -> tuple[str, str]:
    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not key:  # বাংলা: fail-closed — নীরব স্কিপ নয়।
        raise SystemExit(
            "--write-এর জন্য SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY দরকার (Infisical থেকে বুট)। exit 2।")
    return url, key


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true",
                      help="বাংলা: অফলাইন ইঞ্জিন-স্বাস্থ্য — গ্রাফ→সারি তৈরি হয় (exit 1 যদি না হয়)।")
    mode.add_argument("--write", action="store_true", help="Supabase upsert + Redis ক্যাশ rebuild।")
    mode.add_argument("--json", action="store_true", help="সারি-সারাংশ JSON stdout-এ।")
    parser.add_argument("--skip-cache", action="store_true", help="write-এ রিডিস-ক্যাশ বাদ।")
    args = parser.parse_args(list(argv) if argv is not None else None)

    rows = build_rows(ROOT)
    if not rows:
        print("::error::SSOT sync: guardian-গ্রাফ খালি — কোনো সারি তৈরি হয়নি।", file=sys.stderr)
        return 1

    if args.check:
        print(f"OK: {len(rows)} module-সারি guardian-গ্রাফ থেকে তৈরি হয়েছে (offline check)।")
        return 0
    if args.json:
        print(json.dumps({"modules": len(rows),
                          "areas": len({r["area"] for r in rows}),
                          "entrypoints": sum(1 for r in rows if r["entrypoint"]),
                          "in_cycle": sum(1 for r in rows if r["in_cycle"]),
                          "unreachable": sum(1 for r in rows if not r["reachable"])},
                         ensure_ascii=False))
        return 0

    url, key = _credentials()
    report = upsert_rows(rows, url, key)
    cache_label = None
    if not args.skip_cache:
        statuses = fetch_statuses(url, key)
        cache_label = rebuild_cache(rows, statuses, sha=os.environ.get("GITHUB_SHA", ""))
    print(json.dumps({**report, "cache": cache_label or "skipped_or_failed"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
