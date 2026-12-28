#!/usr/bin/env python3
"""SOP checklist runner — প্রি-মার্জ verification SOP-এর machine steps।

কেন: docs/runbooks/sop-checklist.md-এর মানবিক SOP-এর প্রতিটি ধাপের পাশে
একটি read-only machine probe থাকে; এই runner সেগুলি চালিয়ে pass/fail +
evidence লাইন দেয়, যাতে merge-এর আগে checklist-শুধু-কাগজে না থাকে।

Probe গুলি (সবই read-only, কোনো --write নেই):
  1. agent-catalog-fresh   — committed catalog এর সঙ্গে এখনকার tree মেলে
  2. surface-manifest      — committed surface manifest-এর সঙ্গে drift নেই
  3. cli-registry          — manual_tools.yml ↔ disk consistency
  4. triage-gate-demo      — failure_triage gate 4 outcome-এ সঠিক আচরণ
  5. guardian-json-purity  — guardian `--json --check` stdout খাঁটি JSON
  6. labs-json-contract    — verification labs-এর run-mode গুলি JSON ফেরত

Modes: default text · --json (agent contract) · --format md · --fail-on-fail (exit 1)
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def probe_catalog(root: Path) -> tuple[bool, str]:
    mod = _load("sop_catalog_mod", root / "ops/ci/generate_agent_catalog.py")
    committed_path = root / "docs/generated/agent_catalog.json"
    if not committed_path.exists():
        return False, "agent_catalog.json missing (run generate_agent_catalog.py --write)"
    committed = json.loads(committed_path.read_text(encoding="utf-8"))
    committed.pop("generatedAt", None)
    report = mod.diff_catalogs(committed, mod.build_catalog(root))
    return (not report["drift"], "no drift" if not report["drift"] else "catalog drift — regenerate")


def probe_surface(root: Path) -> tuple[bool, str]:
    mod = _load("sop_surface_mod", root / "ops/ci/repo_surface_manifest.py")
    committed_path = root / "docs/generated/repo_surface_manifest.json"
    if not committed_path.exists():
        return False, "repo_surface_manifest.json missing (run repo_surface_manifest.py --write)"
    committed = json.loads(committed_path.read_text(encoding="utf-8"))
    committed.pop("generatedAt", None)
    diff = mod.diff_manifests(committed, mod.collect_surface(root))
    return (not diff["drift"], "no surface drift" if not diff["drift"] else "; ".join(mod.render_lines(diff)[:3]))


def probe_registry(root: Path) -> tuple[bool, str]:
    mod = _load("sop_registry_mod", root / "ops/ci/cli_registry_check.py")
    report = mod.check_registry(root)
    return (not report["errors"],
            f"entries={report['entries']} errors={len(report['errors'])} warnings={len(report['warnings'])}")


def probe_triage(root: Path) -> tuple[bool, str]:
    mod = _load("sop_triage_mod", root / "ops/ci/failure_triage.py")
    cases = [
        # (jobs, files, expected gate outcome) — classify() → ["gate"]["outcome"]
        (["ci-pr"], ["docs/generated/agent_catalog.json"], "pass"),   # script-fixable
        ([], [], "kill"),                                            # no evidence (Q1)
        (["pytest"], ["apps/core/x.py"], "chain"),                   # llm-fixable + files
        (["Some Job"], [], "downgrade"),                             # human, unmapped
    ]
    ok = True
    seen: list[str] = []
    for jobs, files, expected in cases:
        outcome = mod.classify(jobs, files)["gate"]["outcome"]
        seen.append(f"{expected}={outcome}")
        ok = ok and outcome == expected
    return ok, " ".join(seen)


def probe_guardian(root: Path) -> tuple[bool, str]:
    script = root / "ops/ci/architecture_gap_guardian.py"
    if not script.exists():
        return False, "guardian missing"
    proc = subprocess.run([sys.executable, str(script), "--json", "--check"], cwd=str(root),
                          capture_output=True, text=True, timeout=300)
    try:
        json.loads(proc.stdout)
        return True, f"stdout pure JSON (exit={proc.returncode})"
    except (json.JSONDecodeError, ValueError):
        return False, "stdout not pure JSON under --json"


def probe_labs(root: Path) -> tuple[bool, str]:
    mod = _load("sop_labs_mod", root / "ops/ci/verification_labs.py")
    run_labs = [lab for lab in mod.LABS if lab[2] == "run"]
    results = [mod.run_lab(root, *lab) for lab in run_labs]
    bad = [r["name"] for r in results if r["status"] == "fail"]
    return (not bad, "all run-labs JSON-valid" if not bad else f"failing: {', '.join(bad)}")


PROBES: list[tuple[str, str, Callable[[Path], tuple[bool, str]]]] = [
    ("agent-catalog-fresh", "Committed agent catalog matches ops/Tower/registry surface", probe_catalog),
    ("surface-manifest", "Committed repo surface manifest has no drift", probe_surface),
    ("cli-registry", "manual_tools.yml consistent with disk", probe_registry),
    ("triage-gate-demo", "Failure-triage 7Q gate demo outcomes correct", probe_triage),
    ("guardian-json-purity", "Guardian --json stdout is pure JSON", probe_guardian),
    ("labs-json-contract", "Verification labs run-mode tools emit valid JSON", probe_labs),
]


def run_sop(root: Path) -> dict[str, Any]:
    steps = []
    for step_id, title, probe in PROBES:
        try:
            passed, evidence = probe(root)
        except Exception as exc:  # noqa: BLE001 — SOP রিপোর্টে ভাঙা probe-ও দেখাতে হয়
            passed, evidence = False, f"{type(exc).__name__}: {exc}"
        steps.append({"id": step_id, "title": title, "status": "pass" if passed else "fail",
                      "evidence": evidence})
    return {"schema": 1, "steps": steps,
            "summary": {"total": len(steps),
                        "pass": sum(s["status"] == "pass" for s in steps),
                        "fail": sum(s["status"] == "fail" for s in steps)}}


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [f"## SOP checklist: {s['pass']}/{s['total']} pass", "",
             "| # | Step | Status | Evidence |", "|---|---|---|---|"]
    for i, step in enumerate(report["steps"], 1):
        lines.append(f"| {i} | {step['title']} | {step['status']} | {step['evidence']} |")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT), help="repo root (default: parents[2])")
    parser.add_argument("--format", choices=["text", "md"], default="text")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    parser.add_argument("--fail-on-fail", action="store_true", help="কোনো step fail হলে exit 1")
    args = parser.parse_args(argv)
    report = run_sop(Path(args.root))
    s = report["summary"]
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.format == "md":
        print(render_markdown(report))
    else:
        for step in report["steps"]:
            print(f"[{step['status']}] {step['id']}: {step['evidence']}")
        print(f"sop: pass={s['pass']}/{s['total']}")
    return 1 if (args.fail_on_fail and s["fail"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
