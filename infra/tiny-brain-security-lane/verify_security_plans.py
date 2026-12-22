"""Security-officer plan verification + auto-fix harness.

বাংলা: ট্রেইন করা শেখার (traces) আসলে কাজে লাগে কিনা তা verify করে এবং fix করে:
  1. প্রতিটি trace-এর strategy.steps রিয়েল tool catalog-এ (tool_catalog_manifest.json)
     আছে কিনা চেক করে; না থাকলে nearest-match remap বা drop করে (auto-fix)।
  2. L1 CPU classifier (infra/hf-tiny-brain-space/tiny_brain.py) আসলে ট্রেইন হয়
     কিনা + validation accuracy রিপোর্ট করে (security officer vocabulary cover)।
  3. cleaned traces + verification_report.json লেখে; unfixable issue থাকলে fail-closed (exit 2)।

stdlib only — sandbox-এ চলে। CLI: ``python infra/tiny-brain-security-lane/verify_security_plans.py``
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SEED = HERE / "traces_seed.jsonl"
MANIFEST = HERE / "tool_catalog_manifest.json"
CLEANED = HERE / "traces_seed.cleaned.jsonl"
REPORT = HERE / "verification_report.json"


def load_manifest() -> dict[str, Any]:
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    valid = {c["step_id"]: c for c in data["capabilities"]}
    return data, valid


def _nearest_step_id(bad: str, valid: dict[str, Any]) -> str | None:
    """Fuzzy match a bad step id to a known one (prefix / token overlap)."""
    bad_l = bad.lower()
    # exact real-name reverse lookup
    for sid, cap in valid.items():
        if cap["real_name"].lower().replace(".", "_") == bad_l or cap["real_name"].lower() == bad_l:
            return sid
    # prefix / substring
    for sid in valid:
        if sid.startswith(bad_l[:6]) or bad_l[:6] in sid:
            return sid
    return None


def fix_trace(trace: dict[str, Any], valid: dict[str, Any], fixes: list[dict[str, Any]]) -> dict[str, Any]:
    steps = trace.get("strategy", {}).get("steps", [])
    new_steps: list[str] = []
    changed = False
    for step in steps:
        if step in valid:
            new_steps.append(step)
        else:
            match = _nearest_step_id(step, valid)
            if match:
                new_steps.append(match)
                changed = True
                fixes.append({"trace_id": trace.get("trace_id"), "action": "remap", "from": step, "to": match})
            else:
                changed = True
                fixes.append({"trace_id": trace.get("trace_id"), "action": "drop", "step": step})
    if changed:
        trace = json.loads(json.dumps(trace, ensure_ascii=False))
        trace["strategy"] = {"key": trace["strategy"]["key"], "steps": new_steps}
    return trace


def run_l1_status() -> dict[str, Any] | None:
    """Train + report the L1 classifier (proves the security-officer vocabulary is learnable)."""
    tb = HERE.parent / "hf-tiny-brain-space"
    if str(tb) not in sys.path:
        sys.path.insert(0, str(tb))
    try:
        from tiny_brain import TinySecurityIntentBrain  # type: ignore
        brain = TinySecurityIntentBrain.train_from_file()
        return brain.status
    except Exception as exc:  # pragma: no cover - environment dependent
        return {"error": f"{type(exc).__name__}: {exc}"}


def main(argv: list[str] | None = None) -> int:
    seed_path = Path(argv[0]) if argv else SEED
    manifest_data, valid = load_manifest()

    raw = seed_path.read_text(encoding="utf-8").splitlines()
    traces = [json.loads(line) for line in raw if line.strip()]

    fixes: list[dict[str, Any]] = []
    cleaned = [fix_trace(t, valid, fixes) for t in traces]

    # Validate the plan contract invariants (mirrors hasValidatedPlanContracts bounds):
    # <=3 steps, steps are known capabilities, no duplicate steps.
    contract_violations = 0
    for t in cleaned:
        steps = t.get("strategy", {}).get("steps", [])
        if len(steps) == 0 or len(steps) > 3 or len(set(steps)) != len(steps):
            contract_violations += 1
            fixes.append({"trace_id": t.get("trace_id"), "action": "contract_violation", "steps": steps})

    CLEANED.write_text(
        "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in cleaned), encoding="utf-8"
    )

    l1 = run_l1_status()
    counts = Counter()
    for t in cleaned:
        counts[t.get("source_kind", "?")] += 1

    report = {
        "seed": seed_path.name,
        "traces_in": len(traces),
        "traces_out": len(cleaned),
        "by_source_kind": dict(sorted(counts.items())),
        "fixes_applied": len(fixes),
        "fix_detail": fixes,
        "contract_violations": contract_violations,
        "manifest_capabilities": len(valid),
        "l1_classifier": l1,
        "verdict": "pass" if contract_violations == 0 else "fail",
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"verified {len(cleaned)} traces, fixes={len(fixes)}, contract_violations={contract_violations}")
    if l1 and "model_only_validation_accuracy" in l1:
        print(f"L1 validation accuracy (model-only)={l1['model_only_validation_accuracy']} "
              f"guarded={l1.get('guarded_route_validation_accuracy')}")
    print(f"verdict={report['verdict']} -> {REPORT}")
    return 2 if contract_violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
