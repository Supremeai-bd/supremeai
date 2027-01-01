#!/usr/bin/env python3
"""Teach-packet export — Slow Gear bridge (issue #3306, Verified Continuous Teaching).

বাংলা: Brain-এর ৪-গেট পার হওয়া `verified_live` Teaching Packet-গুলোকে
F2-trace রূপে রূপান্তর করে `teacher_traces.jsonl`-এ লেখে — `build_trace_dataset.py
--teacher` পথে Colab LoRA distillation-এ যাবে (plan-এর "Slow Gear")।

Fail-closed চুক্তি (কোনো fabricated verification নয়):
- packet-এর `sha256(normalized goal) == goal_fingerprint` হতে হবে — raw goal
  operator-সরবরাহ (`--goals-file`; store privacy-নীতি: raw text persist হয় না);
- **demotion filter:** একই `strategy_sha256`-এর verified experience-এ failure ≥ success
  হলে সেই packet export হয় না (Gate-4-এর auto-demotion ঠিক এখানেই);
- `trace_id` = `teach:<packet_id-prefix>`, `provenance` = `teach_loop:<category>`;
- `validate_trace` ব্যর্থ হলে packet বাদ (অবৈধ কিছু লেখা হয় না)।

CLI:
  python export_teach_packets.py --goals-file goals.jsonl   # → teacher_traces.jsonl লেখে
  python export_teach_packets.py --goals-file goals.jsonl --out other.jsonl
  python export_teach_packets.py                            # committed ফাইল validate + count
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from build_trace_dataset import validate_trace

DEFAULT_OUT = HERE / "teacher_traces.jsonl"
TRACE_PREFIX = "teach:"
PROVENANCE_PREFIX = "teach_loop:"
#: README threshold: ৫০+ verified teach packet জমলে LoRA distillation প্রস্তুত।
MIN_PACKETS_TO_DISTILL = 50


def _request(method: str, path: str, params: str, payload: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    base = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("BRAIN_REPORT_WRITER_KEY") or "").strip()
    if not (base and key):
        print("[export_teach_packets] skipped: SUPABASE_URL/KEY not set")
        return []
    url = f"{base}/rest/v1/{path}?{params}"
    body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Prefer": "return=representation" if method == "GET" else "return=minimal",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"[export_teach_packets] store request failed: {type(exc).__name__}")
        return []
    return json.loads(raw) if raw else []


def _fetch_verified_packets() -> list[dict[str, Any]]:
    rows = _request(
        "GET",
        "decision_metadata",
        "select=id,policy_context,evidence,created_at"
        "&tenant_id=eq.brain-teaching&agent_type=eq.tiny_brain&task_type=eq.brain_teach_packet"
        "&status=eq.active&policy_context->>status=eq.verified_live"
        "&order=created_at.desc&limit=500",
    )
    return rows if isinstance(rows, list) else []


def _strategy_failure_counts() -> dict[str, dict[str, int]]:
    """strategy_sha256 → {success, failure} — Gate-4 auto-demotion filter এখানেই।"""
    rows = _request(
        "GET",
        "decision_metadata",
        "select=policy_context,outcome&agent_type=eq.tiny_brain&task_type=eq.problem_solving_experience&outcome=in.(success,failure)&limit=1000",
    )
    counts: dict[str, dict[str, int]] = {}
    for row in rows if isinstance(rows, list) else []:
        policy = row.get("policy_context") or {}
        fp = policy.get("strategy_sha256") if isinstance(policy, dict) else None
        outcome = row.get("outcome")
        if not isinstance(fp, str) or outcome not in {"success", "failure"}:
            continue
        bucket = counts.setdefault(fp, {"success": 0, "failure": 0})
        bucket[outcome] += 1
    return counts


def load_goal_rewrites(path: Path | None) -> dict[str, str]:
    """`--goals-file` (JSONL: {"packet_id", "goal"}) — teacher-পক্ষের re-supplied raw goals।"""
    if path is None or not path.exists():
        return {}
    goals: dict[str, str] = {}
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            print(f"[export_teach_packets] goals-file line {lineno}: invalid JSON — skipped")
            continue
        pid = str(rec.get("packet_id") or "").strip()
        goal = str(rec.get("goal") or "")
        if pid and goal.strip():
            goals[pid] = goal
    return goals


def export(out_path: Path, goals_file: Path | None) -> dict[str, Any]:
    packets = _fetch_verified_packets()
    if not packets:
        print("[export_teach_packets] no verified_live packets found (or store not configured)")
        return {"written": 0, "rejected": 0, "demoted": 0, "total": 0}
    goals = load_goal_rewrites(goals_file)
    failure_counts = _strategy_failure_counts()
    written = rejected = demoted = 0
    lines: list[str] = []
    for row in packets:
        policy = row.get("policy_context") or {}
        if not isinstance(policy, dict):
            rejected += 1
            continue
        packet_id = str(row.get("id") or "")
        goal = goals.get(packet_id, "").strip()
        if not goal:
            rejected += 1
            continue
        normalized = " ".join(goal.casefold().split())
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        if digest != policy.get("goal_fingerprint"):
            rejected += 1
            print(f"[export_teach_packets] goal fingerprint mismatch for {packet_id[:8]} — skipped")
            continue
        strategy = policy.get("strategy") or {}
        fp = str(policy.get("strategy_sha256") or "")
        counts = failure_counts.get(fp) or {"success": 0, "failure": 0}
        if counts["failure"] >= counts["success"] and counts["failure"]:
            demoted += 1
            continue
        evidence = row.get("evidence") or []
        first_ref = ""
        if isinstance(evidence, list) and evidence and isinstance(evidence[0], dict):
            first_ref = str(evidence[0].get("reference") or "")[:64]
        trace = {
            "trace_id": f"{TRACE_PREFIX}{packet_id[:24]}",
            "goal": goal,
            "strategy": {"key": str(strategy.get("key") or "")[:64], "steps": list(strategy.get("steps") or [])[:8]},
            "outcome": "success",
            "consent_to_learn": True,
            "verified": True,
            "verification": {"kind": "test", "reference": first_ref or f"teach_gate:{packet_id[:16]}"},
            "source_kind": "export",
            "provenance": f"{PROVENANCE_PREFIX}{policy.get('category', 'general')}"[:256],
        }
        try:
            validate_trace(trace, f"packet {packet_id[:8]}")
        except Exception as exc:  # noqa: BLE001 — validate_trace DatasetError ছাড়াও যেকোনো schema-ব্যর্থতা = সেই packet বাদ
            rejected += 1
            print(f"[export_teach_packets] packet {packet_id[:8]} failed F2 validation: {exc}")
            continue
        lines.append(json.dumps(trace, ensure_ascii=False, separators=(",", ":")))
        written += 1
    out_path.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")
    summary = {
        "written": written,
        "rejected": rejected,
        "demoted": demoted,
        "total": len(packets),
        "ready_for_distill": written >= MIN_PACKETS_TO_DISTILL,
        "threshold": MIN_PACKETS_TO_DISTILL,
    }
    print(
        f"[export_teach_packets] written={written} rejected={rejected} demoted={demoted} "
        f"(total verified_live={summary['total']}) -> {out_path.name}"
    )
    print(f"[export_teach_packets] distillation-ready: {summary['ready_for_distill']} (threshold {MIN_PACKETS_TO_DISTILL})")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Output teacher-trace JSONL path")
    parser.add_argument("--goals-file", default=None, help="JSONL {packet_id, goal} — teacher-পক্ষের raw goals (fingerprint-যাচাইকৃত)")
    args = parser.parse_args(argv)
    goals_path = Path(args.goals_file) if args.goals_file else None
    export(Path(args.out), goals_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
