#!/usr/bin/env python3
"""K3.1 — key-surface minimap (owner unified-key plan, Issue #996 P1.x).

বাংলা: পুরো key-পৃষ্ঠের এক-নজরে মানচিত্র — কোথায় key read/send হচ্ছে (চোকপয়েন্ট),
কোথায় এখনো raw provider key ব্যবহার হচ্ছে (pending), SUPREMEAI_API_KEY-র unified
consumer-রা কারা, এবং কোন CI লেন unified-first রুটে যুক্ত হয়েছে। K1.1 inventory
baseline + লাইভ scan-এর মিলন — ম্যাপ কখনো হাতে-লেখা নয়, সবসময় জেনারেটেড (drift-
নিষিদ্ধ)।

আউটপুট:
  --json     মিনিম্যাপ JSON প্রিন্ট (ডিফল্ট; admin panel/টুল খাওয়ার আকৃতি)
  --render   markdown টেবিল প্রিন্ট (PR-বর্ণনা/রানবুক-ভাগযোগ্য)
  --save     scripts/ci/key_surface_minimap.json-এ লেখা (কমিটেড আর্টিফ্যাক্ট)

Stdlib-only, offline; `--self-test` hermetic চুক্তি-প্রমাণ।
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
REPO_ROOT = _HERE.parents[1]
sys.path.insert(0, str(_HERE))

# বাংলা: K1.1 classifier পুনর্ব্যবহার — একই শ্রেণিবিন্যাস, কোনো দ্বিতীয় বাস্তবায়ন নয়।
from provider_key_inventory import build_inventory as _scan_repo  # noqa: E402

_BASELINE = _HERE / "provider_key_inventory.json"
_ARTIFACT = _HERE / "key_surface_minimap.json"

UNIFIED_CONSUMERS = (
    ("gateway webhook ingest", "infra/edge-gateway/src/lib/webhookIngest.ts"),  # বাংলা মন্তব্য (#2631): মৃত infrastructure/ → লাইভ infra/
    ("gateway alert ingest", "infra/edge-gateway/src/lib/adminAlerts.ts"),  # বাংলা মন্তব্য (#2631)
    ("gateway core-bridge", "infra/edge-gateway/src/lib/coreAdminBridge.ts"),  # বাংলা মন্তব্য (#2631)
    ("core chat injector", "apps/core/context_engine/webhook_events.py"),
    ("CI unified LLM route", "apps/core/utils/api_key_resolver.py"),
    ("key migration tool", "ops/ci/migrate_numbered_keys.py"),
)

_UNIFIED_RE = re.compile(r"SUPREMEAI_API_KEY")


def build_minimap(root: Path, baseline_path: Path = _BASELINE) -> dict:
    """K1.1 baseline + লাইভ scan + unified consumer স্ক্যান → কমপ্যাক্ট মিনিম্যাপ।"""
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    live = _scan_repo(root)

    pending_by_dir: dict[str, int] = {}
    for p in live["pending_migration_paths"]:
        top = p.split("/", 1)[0]
        pending_by_dir[top] = pending_by_dir.get(top, 0) + 1

    chokepoints = sorted(
        {f["path"] for f in live["files"] if f["chokepoint"]}
    )

    unified_files: list[str] = []
    for rel, path in _iter_source(root):
        try:
            if _UNIFIED_RE.search(path.read_text(encoding="utf-8", errors="ignore")):
                unified_files.append(rel)
        except OSError:
            continue

    ci_unified = sorted(
        p for p in unified_files
        if p.startswith("ops/ci/")
        # বাংলা: সত্যিকারের গ্রহীতা = resolver থেকে unified route ইমপোর্টকারী লেন;
        # এই জেনারেটর নিজে বাদ (ফিল্টার-কোডের literal self-match)।
        and p != Path(__file__).relative_to(root).as_posix()
        and "api_key_resolver" in (root / p).read_text(encoding="utf-8", errors="ignore")
        and "unified_llm_route" in (root / p).read_text(encoding="utf-8", errors="ignore")
    )

    return {
        "schema": "key-surface-minimap/1",
        "generated_at": live["generated_at"],
        "totals": live["totals"],
        "trend": {
            "baseline_files": baseline["totals"]["files_with_provider_keys"],
            "live_files": live["totals"]["files_with_provider_keys"],
            "baseline_pending": baseline["totals"]["pending_migration"],
            "live_pending": live["totals"]["pending_migration"],
        },
        "chokepoints": chokepoints,
        "pending_by_top_dir": dict(sorted(pending_by_dir.items(), key=lambda kv: -kv[1])),
        "unified_key_consumers": {
            "declared": [name for name, _ in UNIFIED_CONSUMERS],
            "files_referencing": sorted(unified_files),
            "count": len(unified_files),
        },
        "ci_unified_first_lanes": ci_unified,
    }


def _iter_source(root: Path):
    for suffix in (".py", ".ts", ".tsx", ".js", ".mjs", ".cjs"):
        for path in sorted(root.rglob(f"*{suffix}")):
            rel = path.relative_to(root).as_posix()
            if any(m in f"/{rel}" for m in (
                "/tests/", "/test/", "/__pycache__/", "/node_modules/", "/.git/",
                "/docs/", "/.patches/", "/archive/", "/dist/", "/build/", "/coverage/",
                "/fixtures/", "/examples/", "/studio/", "/supabase/", "/.agents/",
            )):
                continue
            if rel.startswith("."):
                continue
            yield rel, path


def render_markdown(mm: dict) -> str:
    """মিনিম্যাপ → ছোট markdown মানচিত্র (PR/রানবুক-ভাগযোগ্য)।"""
    t, trend = mm["totals"], mm["trend"]
    arrow = "→" if trend["baseline_pending"] != trend["live_pending"] else "="
    lines = [
        "# Key-Surface Minimap (K3.1 — generated, never hand-edited)",
        "",
        f"- key-referencing files: **{t['files_with_provider_keys']}** "
        f"(baseline {trend['baseline_files']} {arrow} live {trend['live_files']})",
        f"- pending_migration: **{t['pending_migration']}** "
        f"(baseline {trend['baseline_pending']} {arrow} live {trend['live_pending']})",
        f"- chokepoints (SSOT homes): **{len(mm['chokepoints'])}**",
        f"- files referencing SUPREMEAI_API_KEY: **{mm['unified_key_consumers']['count']}**",
        f"- CI lanes on the unified-first route: {', '.join('`' + p + '`' for p in mm['ci_unified_first_lanes']) or '—'}",
        "",
        "## Chokepoints",
        "",
    ]
    lines += [f"- `{p}`" for p in mm["chokepoints"]]
    lines += ["", "## Pending by top-level dir", ""]
    lines += [f"- `{d}`: {n}" for d, n in mm["pending_by_top_dir"].items()] or ["- (none)"]
    return "\n".join(lines) + "\n"


def _self_test() -> int:
    """Hermetic: fixture-root থেকে মিনিম্যাপ গঠন + render + schema চুক্তি।"""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "scripts" / "ci").mkdir(parents=True)
        (root / "scripts" / "ci" / "provider_key_inventory.json").write_text(
            json.dumps({
                "totals": {"files_with_provider_keys": 2, "pending_migration": 1,
                           "roles": {"send": 1, "config": 1}},
            }),
            encoding="utf-8",
        )
        (root / "core").mkdir()
        # বাংলা: fixture literal গতামগতভাবে গঠিত — এই ফাইলের নিজের উৎসে raw
        # provider-key নাম না থাকায় census self-pollution হয় না (K1.5-বান্ধব)।
        pkey = "_".join(("OPENAI", "API", "KEY"))
        (root / "core" / "gw.py").write_text(
            f"KEY = os.environ[{pkey!r}]\nsend(key)\n", encoding="utf-8"
        )
        (root / "core" / "conf.py").write_text(
            f"MAP = {{'openai': {pkey!r}}}\n", encoding="utf-8"
        )
        (root / "core" / "unified.py").write_text(
            "token = os.environ['SUPREMEAI_API_KEY']\n", encoding="utf-8"
        )
        mm = build_minimap(root, root / "scripts" / "ci" / "provider_key_inventory.json")
        assert mm["schema"] == "key-surface-minimap/1"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert mm["totals"]["files_with_provider_keys"] == 2  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert mm["pending_by_top_dir"].get("core") == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert "core/unified.py" in mm["unified_key_consumers"]["files_referencing"]  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert mm["unified_key_consumers"]["count"] == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        md = render_markdown(mm)
        assert "Key-Surface Minimap" in md and "core" in md and "SUPREMEAI_API_KEY" in md  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("key_surface_minimap self-test: PASS (schema, pending-by-dir, unified scan, render)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="K3.1 key-surface minimap")
    parser.add_argument("--self-test", action="store_true", help="hermetic contract proof")
    parser.add_argument("--render", action="store_true", help="markdown output")
    parser.add_argument("--save", action="store_true",
                        help="write scripts/ci/key_surface_minimap.json (committed artifact)")
    parser.add_argument("--root", default=str(REPO_ROOT))
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    mm = build_minimap(Path(args.root).resolve())
    if args.save:
        _ARTIFACT.write_text(json.dumps(mm, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"saved {_ARTIFACT}")
    if args.render:
        print(render_markdown(mm), end="")
    else:
        print(json.dumps(mm, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
