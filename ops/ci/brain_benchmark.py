# বাংলা মন্তব্য: Tiny Brain learning-quality benchmark — golden suite-এর real
# task-success rate (overall + per-category) measured করে baseline-এ pin করা,
# regression হলে fail। Structural floor (assert_suite_floors) আলাদাভাবে অক্ষুণ্ণ।
"""Tiny Brain task-success benchmark (P2).

Runs the committed golden suite (`config/brain_golden_evals.jsonl`) through
the real evaluator (`apps/core/services/brain/golden_eval.run_suite`) and
treats *task success* — passed cases / total, overall and per category — as
the learning-quality metric. Rates are pinned in
`config/brain_benchmark_baseline.json`; `--check` fails on regression
beyond tolerance, a vanished category, or a shrunken suite.

Usage:
  python3 ops/ci/brain_benchmark.py --update-baseline   # pin current measured rates
  python3 ops/ci/brain_benchmark.py --check             # default: regression gate
  python3 ops/ci/brain_benchmark.py --self-test         # synthetic rates (roster mode)
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRAIN_DIR = ROOT / "apps" / "core" / "services" / "brain"
BASELINE_PATH = ROOT / "config" / "brain_benchmark_baseline.json"

OVERALL_TOLERANCE_PTS = 0.5
CATEGORY_TOLERANCE_PTS = 2.0

_FRAC_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")


def _load_golden_eval():
    for p in (str(ROOT), str(BRAIN_DIR)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import golden_eval  # path setup above is the point

    return golden_eval


def _passed_total(value) -> tuple[int, int] | None:
    """Normalize by_category values: dict / [p, t] / 'p/t' string."""
    if isinstance(value, dict):
        p, t = value.get("passed"), value.get("total")
        if isinstance(p, int) and isinstance(t, int):
            return p, t
        return None
    if isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            return int(value[0]), int(value[1])
        except (TypeError, ValueError):
            return None
    if isinstance(value, str):
        m = _FRAC_RE.match(value.strip())
        if m:
            return int(m.group(1)), int(m.group(2))
    return None


def rates_from_report(report: dict) -> dict:
    """{overall_pct, total, by_category_pct} from a run_suite report."""
    total = int(report.get("total") or 0)
    passed = int(report.get("passed") or 0)
    by_category: dict[str, float] = {}
    for category, value in (report.get("by_category") or {}).items():
        pt = _passed_total(value)
        if pt and pt[1] > 0:
            by_category[str(category)] = round(100.0 * pt[0] / pt[1], 1)
    return {
        "overall_pct": round(100.0 * passed / total, 1) if total else 0.0,
        "total": total,
        "passed": passed,
        "by_category_pct": by_category,
    }


def evaluate_rates(current: dict, baseline: dict) -> list[str]:
    """Regression violations vs pinned baseline (empty = clean). Pure."""
    violations: list[str] = []
    base_total = baseline.get("total_cases")
    if isinstance(base_total, int) and current["total"] < base_total:
        violations.append(
            f"suite shrank: total {current['total']} < baseline {base_total}")
    base_overall = baseline.get("overall_pass_rate_pct")
    if isinstance(base_overall, (int, float)) \
            and current["overall_pct"] < base_overall - OVERALL_TOLERANCE_PTS:
        violations.append(
            f"overall task-success {current['overall_pct']:.1f}% < baseline "
            f"{base_overall:.1f}% - {OVERALL_TOLERANCE_PTS}pt tolerance")
    base_cats = baseline.get("by_category_pass_rate_pct") or {}
    now_cats = current.get("by_category_pct") or {}
    for category, floor in sorted(base_cats.items()):
        if category not in now_cats:
            violations.append(f"category vanished: {category}")
        elif now_cats[category] < floor - CATEGORY_TOLERANCE_PTS:
            violations.append(
                f"category {category}: {now_cats[category]:.1f}% < baseline "
                f"{floor:.1f}% - {CATEGORY_TOLERANCE_PTS}pt tolerance")
    return violations


def run_benchmark() -> dict:
    golden_eval = _load_golden_eval()
    cases = golden_eval.load_cases()
    golden_eval.assert_suite_floors(cases)
    report = golden_eval.run_suite(cases)
    return rates_from_report(report)


def _self_test() -> int:
    ok = True

    def expect(label: str, violations: list[str], should_fail: bool) -> None:
        nonlocal ok
        failed = len(violations) > 0
        good = failed == should_fail
        ok = ok and good
        print(f"self-test {label}: {'OK' if good else 'FAIL'} ({len(violations)} violation(s))")
        if not good:
            for v in violations:
                print(f"  ! {v}")

    baseline = {"total_cases": 100, "overall_pass_rate_pct": 98.0,
                "by_category_pass_rate_pct": {"route": 100.0, "abstain": 90.0}}
    expect("perfect run passes",
           evaluate_rates({"overall_pct": 100.0, "total": 103,
                           "by_category_pct": {"route": 100.0, "abstain": 100.0}},
                          baseline), False)
    expect("overall regression caught",
           evaluate_rates({"overall_pct": 90.0, "total": 103,
                           "by_category_pct": {"route": 100.0, "abstain": 90.0}},
                          baseline), True)
    expect("category regression caught",
           evaluate_rates({"overall_pct": 99.0, "total": 103,
                           "by_category_pct": {"route": 100.0, "abstain": 50.0}},
                          baseline), True)
    expect("suite shrink caught",
           evaluate_rates({"overall_pct": 100.0, "total": 57,
                           "by_category_pct": {"route": 100.0, "abstain": 90.0}},
                          baseline), True)
    # report-shape normalization (dict / fraction-string forms)
    rates = rates_from_report({"total": 4, "passed": 3,
                               "by_category": {"a": {"passed": 1, "total": 2},
                                               "b": "2/2"}})
    good = rates["overall_pct"] == 75.0 and rates["by_category_pct"] == {"a": 50.0, "b": 100.0}
    ok = ok and good
    print(f"self-test report normalization: {'OK' if good else 'FAIL'} ({rates})")

    # Real golden suite loads and meets the structural floor count.
    try:
        cases = _load_golden_eval().load_cases()
        good = len(cases) >= 57
    except Exception as exc:  
        good = False
        print(f"self-test golden load detail: {exc}")
    ok = ok and good
    print(f"self-test golden suite loads (>=57 cases): {'OK' if good else 'FAIL'}")

    print("brain_benchmark self-test:", "OK" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in argv:
        return _self_test()

    try:
        current = run_benchmark()
    except Exception as exc:  # benchmark failure must be loud
        print(f"brain_benchmark: FAIL — evaluator error: {type(exc).__name__}: {exc}")
        return 1
    print(f"brain_benchmark: task-success {current['passed']}/{current['total']} "
          f"= {current['overall_pct']:.1f}%")
    for category, pct in sorted(current["by_category_pct"].items()):
        print(f"  {pct:5.1f}%  {category}")

    if "--update-baseline" in argv:
        payload = {
            "_comment": "Tiny Brain golden task-success floors (P2). Regenerate "
                        "via ops/ci/brain_benchmark.py --update-baseline.",
            "generated_by": "ops/ci/brain_benchmark.py",
            "total_cases": current["total"],
            "overall_pass_rate_pct": current["overall_pct"],
            "by_category_pass_rate_pct": current["by_category_pct"],
        }
        BASELINE_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"brain_benchmark: pinned -> {BASELINE_PATH}")
        return 0

    try:
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  
        print(f"brain_benchmark: FAIL — baseline unreadable ({exc}); run --update-baseline")
        return 1
    violations = evaluate_rates(current, baseline)
    if violations:
        print(f"brain_benchmark: {len(violations)} violation(s)")
        for v in violations:
            print(f"  FAIL {v}")
        return 1
    print("brain_benchmark: OK (task-success within pinned floors)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
