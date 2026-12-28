# বাংলা মন্তব্য: critical module coverage baseline — measured percent-কে
# config/coverage_baseline.json-এ pin করে, পরের run-এ tolerance ছাড়িয়ে
# কমলে regression হিসেবে ধরে (ruff ratchet-এর coverage সংস্করণ)।
"""Critical-module coverage baseline (P2).

Pins measured line-coverage percentages for critical modules into
`config/coverage_baseline.json`. `--check` re-measures (running the listed
test patterns under `coverage.py`) and fails if any pinned module drops
more than the tolerance, disappears from measurement, or a critical
module is newly measured without being pinned.

Critical set (fail-closed / money-path code first):
  - brain dataset_schema + experience_mining (Part 5 consent/schema gates)
  - llm retry_failover (provider rotation / recovery)
  - ops/ci select_tests + diff_coverage_gate (these CI gates themselves)

Usage:
  python3 ops/ci/coverage_baseline.py --update-baseline   # (re)pin measured floors
  python3 ops/ci/coverage_baseline.py --check             # default: regression gate
  python3 ops/ci/coverage_baseline.py --self-test         # synthetic, roster mode
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = ROOT / "config" / "coverage_baseline.json"
GENERATOR_NOTE = "ops/ci/coverage_baseline.py"

CRITICAL_MODULES = [
    "apps/core/services/brain/dataset_schema.py",
    "apps/core/services/brain/experience_mining.py",
    "apps/core/llm/llm_gateway/retry_failover.py",
    "ops/ci/select_tests.py",
    "ops/ci/diff_coverage_gate.py",
    # audit roadmap Phase 2.2 (2026-12-28): config/money-path modules —
    # config registry (dynamic settings SSOT), gateway L3 dynamic config layer,
    # alert ingest endpoint (CI caller). Floors measured via PYTEST_PATTERNS.
    "apps/core/services/config_registry.py",
    "apps/gateway/service/config_layer_routes.py",
    "ops/ops/send_alert.py",
]
TEST_PATTERNS = [
    "test_adoption_tiny_brain_mining.py",
    "test_adoption_llm_recipes.py",
    "test_adoption_roadmap_gates.py",
]
# audit roadmap Phase 2.2 (2026-12-28): pytest-style test files (unittest discover
# এ নামে না — pytest সরাসরি path নেয়)। প্রতিটি entry একটি বাস্তব test ফাইল।
PYTEST_PATTERNS = [
    "apps/core/tests/services/test_config_registry.py",
    "tests/ci/test_dynamic_audit_p1_persistence.py",
    "tests/test_send_alert_endpoint_resolution.py",
]
DEFAULT_TOLERANCE_PTS = 2.0


def evaluate(current: dict[str, float], baseline: dict[str, float],
             tolerance_pts: float) -> list[str]:
    """Regression violations (empty = clean). Pure function."""
    violations: list[str] = []
    for module, floor in sorted(baseline.items()):
        if module not in current:
            violations.append(f"{module}: pinned at {floor:.1f}% but not measured now")
        elif current[module] < floor - tolerance_pts:
            violations.append(
                f"{module}: {current[module]:.1f}% < baseline {floor:.1f}% "
                f"- {tolerance_pts:.1f}pt tolerance (regression)"
            )
    for module in sorted(current):
        if module not in baseline:
            violations.append(f"{module}: measured {current[module]:.1f}% but not pinned "
                              "in baseline (run --update-baseline)")
    return violations


def _percent_for(files: dict, module: str) -> float | None:
    if module in files:
        return float(files[module]["summary"]["percent_covered"])
    suffix_hits = [v for k, v in files.items() if k.endswith("/" + module)]
    if len(suffix_hits) == 1:
        return float(suffix_hits[0]["summary"]["percent_covered"])
    return None


def measure(modules: list[str] = CRITICAL_MODULES,
            patterns: list[str] = TEST_PATTERNS,
            root: Path = ROOT,
            pytest_patterns: list[str] | None = None) -> tuple[dict[str, float], list[str]]:
    """Run test patterns under coverage.py; return {module: pct} + warnings.

    বাংলা (2026-12-28): unittest-discover patterns-এর পাশাপাশি pytest-style
    ফাইলও (``pytest_patterns``) একই coverage ফাইলে append করে চালানো হয় —
    নতুন config/alert critical modules-এর বাস্তব মাপ pytest ফাইলেই আছে।
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = "apps:apps/core" + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    warnings: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        cov_file = str(Path(td) / ".coverage")
        env["COVERAGE_FILE"] = cov_file
        for pattern in patterns:
            proc = subprocess.run(
                [sys.executable, "-m", "coverage", "run", "--append",
                 "-m", "unittest", "discover", "-s", "tests", "-p", pattern],
                cwd=str(root), env=env, capture_output=True, text=True,
                timeout=900, check=False,
            )
            if proc.returncode != 0:
                tail = (proc.stdout + proc.stderr)[-400:].replace("\n", " | ")
                warnings.append(f"test pattern {pattern} exited {proc.returncode}: {tail}")
        for pfile in (pytest_patterns if pytest_patterns is not None else PYTEST_PATTERNS):
            proc = subprocess.run(
                [sys.executable, "-m", "coverage", "run", "--append",
                 "-m", "pytest", "-q", pfile],
                cwd=str(root), env=env, capture_output=True, text=True,
                timeout=900, check=False,
            )
            if proc.returncode != 0:
                tail = (proc.stdout + proc.stderr)[-400:].replace("\n", " | ")
                warnings.append(f"pytest pattern {pfile} exited {proc.returncode}: {tail}")
        cov_json = Path(td) / "cov.json"
        proc = subprocess.run(
            [sys.executable, "-m", "coverage", "json", "-o", str(cov_json)],
            cwd=str(root), env=env, capture_output=True, text=True, timeout=300, check=False,
        )
        if proc.returncode != 0 or not cov_json.is_file():
            raise RuntimeError(f"coverage json failed: {proc.stderr[-500:]}")
        files = json.loads(cov_json.read_text(encoding="utf-8")).get("files") or {}
    current: dict[str, float] = {}
    for module in modules:
        pct = _percent_for(files, module)
        if pct is not None:
            current[module] = round(pct, 1)
    return current, warnings


def _load_baseline(path: Path = BASELINE_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _self_test() -> int:
    from _ci_cli_helpers import SelfTestRunner

    runner = SelfTestRunner("coverage_baseline")
    expect = runner.expect

    base = {"a.py": 90.0, "b.py": 50.0}
    expect("within tolerance passes",
           evaluate({"a.py": 89.0, "b.py": 50.0}, base, 2.0), False)
    expect("regression beyond tolerance caught",
           evaluate({"a.py": 80.0, "b.py": 50.0}, base, 2.0), True)
    expect("unpinned module caught",
           evaluate({"a.py": 90.0, "b.py": 50.0, "c.py": 10.0}, base, 2.0), True)
    expect("disappeared module caught",
           evaluate({"a.py": 90.0}, base, 2.0), True)

    # End-to-end measurement on a synthetic partially-covered module.
    # বাংলা মন্তব্য: bare Tier 1 runner-এ `coverage` প্যাকেজ না থাকলে ক্র্যাশ না করে
    # pure unit assertions পাস করে বের হবে; coverage থাকলে পূর্ণ subprocess যাচাই চলবে।
    import importlib.util

    if importlib.util.find_spec("coverage") is None:
        runner.record("synthetic measurement (skipped: coverage not installed)", True)
        return runner.finish()

    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        (work / "crit.py").write_text(
            "def hit():\n    return 1\n\n\ndef miss():\n    return 2\n")
        (work / "driver.py").write_text(
            "import crit\ncrit.hit()\n")
        env = dict(os.environ)
        env["COVERAGE_FILE"] = str(work / ".coverage")
        env["PYTHONPATH"] = str(work)
        subprocess.run([sys.executable, "-m", "coverage", "run",
                        str(work / "driver.py")],
                       cwd=str(work), env=env, capture_output=True, timeout=120, check=False)
        subprocess.run([sys.executable, "-m", "coverage", "json",
                        "-o", str(work / "cov.json")],
                       cwd=str(work), env=env, capture_output=True, timeout=120, check=False)
        files = json.loads((work / "cov.json").read_text(encoding="utf-8")).get("files") or {}
        pct = _percent_for(files, "crit.py")
        runner.record("synthetic measurement", pct is not None and 0 < pct < 100, f"crit.py={pct}%")

    return runner.finish()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in argv:
        return _self_test()

    current, warnings = measure()
    for w in warnings:
        print(f"WARN {w}")
    if not current:
        print("coverage_baseline: FAIL — nothing measured")
        return 1

    if "--update-baseline" in argv:
        payload = {
            "_comment": "Critical-module coverage floors (P2). --check fails on "
                        "regression beyond tolerance_pts. Regenerate via "
                        "ops/ci/coverage_baseline.py --update-baseline.",
            "generated_by": GENERATOR_NOTE,
            "tolerance_pts": DEFAULT_TOLERANCE_PTS,
            "modules": current,
        }
        BASELINE_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"coverage_baseline: pinned {len(current)} module(s) -> {BASELINE_PATH}")
        for module, pct in sorted(current.items()):
            print(f"  {pct:5.1f}%  {module}")
        return 0

    # default: --check
    try:
        baseline_doc = _load_baseline()
    except Exception as exc:
        print(f"coverage_baseline: FAIL — baseline unreadable ({exc}); run --update-baseline")
        return 1
    tolerance = float(baseline_doc.get("tolerance_pts", DEFAULT_TOLERANCE_PTS))
    violations = evaluate(current, baseline_doc.get("modules") or {}, tolerance)
    if violations:
        print(f"coverage_baseline: {len(violations)} violation(s)")
        for v in violations:
            print(f"  FAIL {v}")
        return 1
    print(f"coverage_baseline: OK ({len(current)} critical modules within "
          f"{tolerance:.1f}pt of pinned floors)")
    for module, pct in sorted(current.items()):
        print(f"  {pct:5.1f}%  {module}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
