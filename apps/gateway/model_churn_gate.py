"""Token-churn regression gate for model bumps (radar P-03, issue #1662).

Blocks a model bump when the committed evaluation artifact shows output-token
cost growth >30% or diff churn >2x versus the baseline entry on the SAME
golden task set, without a same-task quality comparison demonstrating
non-regression (admin-ratified reopen of 2026-10-27: "block model changes
that increase token cost by >30% or diff churn >2x without quality
improvement").

Design notes
------------
- Fail-closed everywhere: a missing baseline, a malformed ledger, a malformed
  candidate artifact, a task-set mismatch, or a degenerate baseline metric all
  BLOCK. The gate never invents numbers to allow a bump.
- The gate consumes committed evaluation artifacts; it never runs models.
  Producing the artifact for a candidate model is the bump author's job
  (same-task, golden task set, recorded in the ledger schema below).
- Stdlib only, deterministic, no network, no LLM inference.

Ledger schema (``model_churn_baseline.json``)::

    {
      "schema": "model-churn-ledger/1",
      "entries": {
        "<model_id>": {
          "output_tokens": <int, total output tokens across the task set>,
          "diff_files_changed": <int, files touched by the model's diffs>,
          "task_set_id": "<golden task set identifier>",
          "quality_score": <float | null, same-task quality metric>,
          "measured_at": "<ISO-8601 date the measurement was taken>"
        }
      }
    }

Candidate artifact schema (what a bump author must present)::

    {
      "model_id": "<candidate model id>",
      "baseline_id": "<model id of the incumbent being replaced>",
      "output_tokens": <int>,
      "diff_files_changed": <int>,
      "task_set_id": "<must equal the baseline entry's task_set_id>",
      "quality_comparison": {"quality_score": <float>} | absent
    }

CLI (eval lane)::

    python -m gateway.model_churn_gate --ledger gateway/model_churn_baseline.json \
        --candidate candidate.json    # exit 0 = allow, 2 = block, 3 = config error

Candidate-artifact convention + CI wiring (2026-12-07, dead-code audit WIRE)
---------------------------------------------------------------------------
- **What is a bump:** a PR that changes a *selection slot* (``default``,
  ``fast``, ``coding``, ``vision``) of an existing provider in
  ``gateway/model_registry.json`` from one model id to another. Fallback-chain
  edits, new providers and removed slots have no incumbent to compare against;
  they are reported, not gated. (``DEFAULT_REGISTRY`` in ``model_registry.py``
  is only the seed — the JSON is merged over it and wins at runtime.)
- **Where the evidence lives:** the bump author commits one candidate artifact
  per ``(new model, replaced model)`` pair under
  ``gateway/model_churn_candidates/*.json`` (file name free; suggested
  ``<new-model-id>.json``), and the ledger must hold a measured entry for the
  replaced model. One artifact covers every slot the same swap touches.
- ``--diff-check --base-ref <sha>`` (Tier 1 PR step): every slot change needs a
  matching artifact that the budget evaluation ALLOWS. Missing artifact,
  missing baseline or a budget breach without a quality case → exit 2.
- ``--check`` (fast guard lane, no git): the committed ledger is valid and
  every committed candidate artifact still evaluates to ALLOW.
"""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - fixed argv `git show`, no shell
import sys
from dataclasses import dataclass, field
from pathlib import Path

LEDGER_SCHEMA = "model-churn-ledger/1"

# Admin-ratified budgets (issue #1662, reopened 2026-10-27).
OUTPUT_TOKEN_GROWTH_MAX = 0.30  # >30% output-token cost growth blocks
DIFF_CHURN_RATIO_MAX = 2.0      # >2x diff churn blocks

# Verdict kinds.
ALLOW = "allow"
BLOCK = "block"

REPO_ROOT = Path(__file__).resolve().parents[2]
LEDGER_PATH = Path("apps/gateway/model_churn_baseline.json")
REGISTRY_PATH = Path("apps/gateway/model_registry.json")
CANDIDATE_DIR = Path("apps/gateway/model_churn_candidates")
#: Registry slots whose model id is a bump when it changes.
GATED_SLOTS = ("default", "fast", "coding", "vision")

_REQUIRED_CANDIDATE_FIELDS = ("model_id", "baseline_id", "output_tokens", "diff_files_changed", "task_set_id")
_REQUIRED_BASELINE_FIELDS = ("output_tokens", "diff_files_changed", "task_set_id")


@dataclass
class ChurnVerdict:
    allowed: bool
    kind: str  # ALLOW | BLOCK
    model_id: str
    baseline_id: str | None
    reasons: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)


def load_ledger(path: str | Path) -> dict:
    """Load and shape-validate a churn ledger. Raises ValueError when malformed."""
    with Path(path).open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("ledger root must be an object")
    if data.get("schema") != LEDGER_SCHEMA:
        raise ValueError(f"unsupported ledger schema: {data.get('schema')!r}")
    if not isinstance(data.get("entries"), dict):
        raise ValueError("ledger 'entries' must be an object")
    return data


def _quality_case_holds(candidate: dict, baseline: dict) -> bool:
    """A same-task quality comparison demonstrating non-regression."""
    qc = candidate.get("quality_comparison")
    if not isinstance(qc, dict):
        return False
    cand_q = qc.get("quality_score")
    base_q = baseline.get("quality_score")
    if not isinstance(cand_q, (int, float)) or not isinstance(base_q, (int, float)):
        return False
    return float(cand_q) >= float(base_q)


def evaluate_bump(candidate: dict, ledger: dict) -> ChurnVerdict:
    """Evaluate a candidate-model bump against the ledger. Fail-closed."""
    model_id = candidate.get("model_id") if isinstance(candidate, dict) else None
    baseline_id = candidate.get("baseline_id") if isinstance(candidate, dict) else None

    def _block(kind_reason: str, detail: str) -> ChurnVerdict:
        return ChurnVerdict(False, BLOCK, str(model_id), baseline_id, [f"{kind_reason}: {detail}"])

    if not isinstance(candidate, dict):
        return _block("malformed_candidate", "candidate artifact must be an object")
    if not isinstance(ledger, dict) or not isinstance(ledger.get("entries"), dict):
        return _block("malformed_ledger", "ledger must be an object with an 'entries' object")

    missing = [k for k in _REQUIRED_CANDIDATE_FIELDS if candidate.get(k) is None]
    if missing:
        return _block("malformed_candidate", f"missing fields {missing}")

    entries = ledger["entries"]
    baseline = entries.get(candidate["baseline_id"])
    if not isinstance(baseline, dict):
        return _block("no_baseline", f"no ledger entry for baseline {candidate['baseline_id']!r}")
    missing_base = [k for k in _REQUIRED_BASELINE_FIELDS if baseline.get(k) is None]
    if missing_base:
        return _block("malformed_baseline", f"baseline entry missing fields {missing_base}")

    if candidate["task_set_id"] != baseline["task_set_id"]:
        return _block(
            "task_set_mismatch",
            f"candidate {candidate['task_set_id']!r} vs baseline {baseline['task_set_id']!r}",
        )

    base_out = baseline["output_tokens"]
    base_churn = baseline["diff_files_changed"]
    if not isinstance(base_out, (int, float)) or base_out <= 0:
        return _block("degenerate_baseline", "baseline output_tokens must be > 0")
    if not isinstance(base_churn, (int, float)) or base_churn <= 0:
        return _block("degenerate_baseline", "baseline diff_files_changed must be > 0")

    cand_out = candidate["output_tokens"]
    cand_churn = candidate["diff_files_changed"]
    if not isinstance(cand_out, (int, float)) or cand_out < 0 or not isinstance(cand_churn, (int, float)) or cand_churn < 0:
        return _block("malformed_candidate", "output_tokens/diff_files_changed must be non-negative numbers")

    output_growth = (cand_out - base_out) / base_out
    churn_ratio = cand_churn / base_churn
    metrics = {
        "output_growth": round(output_growth, 6),
        "churn_ratio": round(churn_ratio, 6),
        "output_growth_budget": OUTPUT_TOKEN_GROWTH_MAX,
        "churn_ratio_budget": DIFF_CHURN_RATIO_MAX,
    }

    over_output = output_growth > OUTPUT_TOKEN_GROWTH_MAX
    over_churn = churn_ratio > DIFF_CHURN_RATIO_MAX
    if not (over_output or over_churn):
        return ChurnVerdict(True, ALLOW, str(candidate["model_id"]), baseline_id, ["within budget"], metrics)

    if _quality_case_holds(candidate, baseline):
        return ChurnVerdict(
            True, ALLOW, str(candidate["model_id"]), baseline_id,
            ["over budget but same-task quality comparison shows non-regression"], metrics,
        )

    reasons = []
    if over_output:
        reasons.append(f"output-token growth {output_growth:.1%} exceeds budget {OUTPUT_TOKEN_GROWTH_MAX:.0%} without quality case")
    if over_churn:
        reasons.append(f"diff churn {churn_ratio:.2f}x exceeds budget {DIFF_CHURN_RATIO_MAX:.1f}x without quality case")
    return ChurnVerdict(False, BLOCK, str(candidate["model_id"]), baseline_id, reasons, metrics)


# ── candidate-artifact convention + registry bump detection ──────────────────


@dataclass(frozen=True)
class SlotChange:
    provider: str
    slot: str
    old_model: str
    new_model: str


def registry_slot_changes(old: dict, new: dict) -> tuple[list[SlotChange], list[str]]:
    """Return (gated slot changes, informational notes) between two registries."""
    changes: list[SlotChange] = []
    notes: list[str] = []
    for provider, new_cfg in sorted(new.items()):
        if provider.startswith("_") or not isinstance(new_cfg, dict):
            continue
        old_cfg = old.get(provider)
        if not isinstance(old_cfg, dict):
            notes.append(f"new provider {provider!r} (no incumbent; not gated)")
            continue
        for slot in GATED_SLOTS:
            before, after = old_cfg.get(slot), new_cfg.get(slot)
            if before and after and before != after:
                changes.append(SlotChange(provider, slot, str(before), str(after)))
            elif before and not after:
                notes.append(f"{provider}.{slot} removed (was {before!r}; not gated)")
        if old_cfg.get("fallback") != new_cfg.get("fallback"):
            notes.append(f"{provider}.fallback chain changed (not gated)")
    return changes, notes


def load_candidates(root: Path = REPO_ROOT) -> tuple[dict[tuple[str, str], dict], list[str]]:
    """Load committed candidate artifacts keyed by (model_id, baseline_id)."""
    found: dict[tuple[str, str], dict] = {}
    errors: list[str] = []
    directory = root / CANDIDATE_DIR
    if not directory.is_dir():
        return found, errors
    for path in sorted(directory.glob("*.json")):
        rel = path.relative_to(root).as_posix()
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append(f"{rel}: unreadable/invalid JSON: {exc}")
            continue
        if not isinstance(doc, dict) or not doc.get("model_id") or not doc.get("baseline_id"):
            errors.append(f"{rel}: must be an object with model_id and baseline_id")
            continue
        key = (str(doc["model_id"]), str(doc["baseline_id"]))
        if key in found:
            errors.append(f"{rel}: duplicate artifact for {key[0]!r} replacing {key[1]!r}")
            continue
        found[key] = doc
    return found, errors


def _verdict_line(verdict: ChurnVerdict) -> str:
    return f"{verdict.kind.upper()} {verdict.model_id} (replacing {verdict.baseline_id}): {'; '.join(verdict.reasons)}"


def run_check(root: Path = REPO_ROOT) -> list[str]:
    """Fast-lane gate: ledger valid + every committed candidate still ALLOWs."""
    try:
        ledger = load_ledger(root / LEDGER_PATH)
    except (OSError, ValueError) as exc:
        return [f"ledger {LEDGER_PATH}: {exc}"]
    candidates, failures = load_candidates(root)
    for doc in candidates.values():
        verdict = evaluate_bump(doc, ledger)
        if not verdict.allowed:
            failures.append(_verdict_line(verdict))
    return failures


def run_diff_check(old_registry: dict, new_registry: dict, root: Path = REPO_ROOT) -> tuple[list[str], list[str]]:
    """PR gate: every registry slot bump needs an ALLOWed candidate artifact.

    Returns (failures, informational lines).
    """
    changes, notes = registry_slot_changes(old_registry, new_registry)
    info = list(notes)
    if not changes:
        return [], info
    try:
        ledger = load_ledger(root / LEDGER_PATH)
    except (OSError, ValueError) as exc:
        return [f"ledger {LEDGER_PATH}: {exc}"], info
    candidates, failures = load_candidates(root)
    pairs: dict[tuple[str, str], list[str]] = {}
    for change in changes:
        pairs.setdefault((change.new_model, change.old_model), []).append(f"{change.provider}.{change.slot}")
    for (new_model, old_model), slots in sorted(pairs.items()):
        doc = candidates.get((new_model, old_model))
        where = ", ".join(slots)
        if doc is None:
            failures.append(
                f"bump {old_model!r} -> {new_model!r} ({where}) has no candidate artifact: commit "
                f"{CANDIDATE_DIR.as_posix()}/<file>.json with model_id={new_model!r}, "
                f"baseline_id={old_model!r} (schema in this module's docstring), and make sure "
                f"{LEDGER_PATH.as_posix()} has a measured entry for {old_model!r}"
            )
            continue
        verdict = evaluate_bump(doc, ledger)
        line = f"{_verdict_line(verdict)} [{where}]"
        (info if verdict.allowed else failures).append(line)
    return failures, info


def _registry_at(ref: str, root: Path = REPO_ROOT) -> dict:
    """Registry JSON at a git ref; an absent file means "no incumbents" ({})."""
    # #2567 relocation moved gateway/ -> apps/gateway/, so the registry now lives at
    # apps/gateway/model_registry.json. The git ref path must match the on-disk path
    # (REPO_ROOT / REGISTRY_PATH); using REGISTRY_PATH.as_posix() alone referenced the
    # old gateway/ path and made `git show` fail with a config error on every PR.
    ref_path = (root / REGISTRY_PATH).as_posix()
    proc = subprocess.run(  # nosec B603 B607 - fixed argv, no shell
        ["git", "show", f"{ref}:{ref_path}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        if "does not exist" in proc.stderr or "exists on disk, but not in" in proc.stderr:
            return {}
        raise ValueError(f"git show {ref}:{REGISTRY_PATH.as_posix()} failed: {proc.stderr.strip()}")
    data = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise ValueError("registry root must be an object")  # noqa: TRY004 - caller maps ValueError to a config error
    return data


def _report(title: str, failures: list[str], info: list[str]) -> int:
    for line in info:
        print(f"[model-churn] {line}")
    if failures:
        print(f"[model-churn] {title}: BLOCK — {len(failures)} problem(s)")
        for line in failures:
            print(f"  - {line}")
        return 2
    print(f"[model-churn] {title}: OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Token-churn regression gate for model bumps (#1662)")
    parser.add_argument("--ledger", help="path to model_churn_baseline.json")
    parser.add_argument("--candidate", help="path to candidate evaluation artifact JSON ('-' for stdin)")
    parser.add_argument(
        "--check",
        action="store_true",
        help="CI fast lane: committed ledger valid + every committed candidate artifact ALLOWs",
    )
    parser.add_argument(
        "--diff-check",
        action="store_true",
        help="PR gate: registry slot bumps since --base-ref need an ALLOWed candidate artifact",
    )
    parser.add_argument("--base-ref", help="git ref of the PR base (with --diff-check)")
    args = parser.parse_args(argv)

    if args.check:
        return _report("check", run_check(), [])

    if args.diff_check:
        if not args.base_ref:
            print("BLOCK (config error): --diff-check needs --base-ref", file=sys.stderr)
            return 3
        try:
            old_registry = _registry_at(args.base_ref)
            new_registry = json.loads((REPO_ROOT / REGISTRY_PATH).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"BLOCK (config error): {exc}", file=sys.stderr)
            return 3
        failures, info = run_diff_check(old_registry, new_registry)
        return _report(f"diff-check vs {args.base_ref[:12]}", failures, info)

    if not args.ledger or not args.candidate:
        parser.error("--ledger and --candidate are required (or use --check / --diff-check)")

    try:
        ledger = load_ledger(args.ledger)
    except (OSError, ValueError) as exc:
        print(f"BLOCK (config error): ledger unreadable/invalid: {exc}", file=sys.stderr)
        return 3

    try:
        if args.candidate == "-":
            candidate = json.load(sys.stdin)
        else:
            with open(args.candidate, "r", encoding="utf-8") as f:
                candidate = json.load(f)
    except (OSError, ValueError) as exc:
        print(f"BLOCK (config error): candidate artifact unreadable/invalid: {exc}", file=sys.stderr)
        return 3

    verdict = evaluate_bump(candidate, ledger)
    print(json.dumps({
        "verdict": verdict.kind,
        "model_id": verdict.model_id,
        "baseline_id": verdict.baseline_id,
        "reasons": verdict.reasons,
        "metrics": verdict.metrics,
    }, sort_keys=True))
    return 0 if verdict.allowed else 2


if __name__ == "__main__":
    raise SystemExit(main())
