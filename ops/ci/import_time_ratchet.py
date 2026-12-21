#!/usr/bin/env python3
"""Boot & import-time ratchet — cold-start সুরক্ষা গেট (#1872 Phase 0)।

বাংলা: কোনো এজেন্ট টপ-লেভেলে ভারী লাইব্রেরি ইম্পোর্ট করলে Render free-tier
cold-start সময় নীরবে বেড়ে যায় — কোনো টেস্ট ফেল হয় না, শুধু প্রোডাকশন ধীর হয়।
এই গেট নির্দিষ্ট টার্গেট মডিউল (`apps.gateway.main`, `apps.core.main`,
`apps.gateway.service.app`) প্রতি ট্রায়ালে **পরিষ্কার ইন্টারপ্রিটারে** ইম্পোর্ট করে
CPU-time (process_time — শেয়ার্ড রানারের load থেকে মুক্ত) মাপে, median নেয়
(default ৩ ট্রায়াল) এবং `config/ci/import-time-baseline.json`-এর ceiling-এর
সাথে মিলিয়ে দেখে।

চুক্তি:
- পরিমাপ = CPU-ms median-of-N, প্রতি ট্রায়াল স্বতন্ত্র subprocess (ওয়ার্ম ক্যাশ নয়)।
- median > ceiling → exit 1 (fail-closed; টার্গেট ইম্পোর্ট ব্যর্থ হলেও exit 1 —
  রিপোর কোডই, honest-degradation নয়)।
- ceiling বাড়ানো শুধু `--update-baseline` দিয়ে (median × margin) — বেসলাইন
  diff PR-এ দৃশ্যমান হয়, তাই নীরব বৃদ্ধি অসম্ভব (ratchet-মতবাদ)।
- `--self-test`: hermetic যুক্তি-পরীক্ষা (কোনো টার্গেট ইম্পোর্ট নয়)।

ব্যবহার:
    python ops/ci/import_time_ratchet.py                # gate (default targets)
    python ops/ci/import_time_ratchet.py --self-test    # hermetic
    python ops/ci/import_time_ratchet.py --update-baseline
    python ops/ci/import_time_ratchet.py --json
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess  # nosec B404 - argv is a static list built from config, never shell=True
import sys
import tempfile
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = _REPO_ROOT / "config" / "ci" / "import-time-baseline.json"

# বাংলা: ceiling = median × এই margin — `--update-baseline` বেসলাইন লেখার একমাত্র সূত্র।
UPDATE_MARGIN = 2.5
# বাংলা: bootstrap টার্গেট — বেসলাইন অনুপস্থিত থাকলে `--update-baseline` এই তালিকা থেকে শুরু করে।
DEFAULT_TARGETS = ["apps.core.main", "apps.gateway.main", "apps.gateway.service.app"]
# বাংলা: প্রতি ট্রায়ালের হার্ড টাইমআউট (সেকেন্ড) — hang = fail-closed।
TRIAL_TIMEOUT_S = 120

_MEASURE_SNIPPET = (
    "import importlib, sys, time;"
    "t0 = time.process_time();"
    "importlib.import_module(sys.argv[1]);"
    "print(int((time.process_time() - t0) * 1000))"
)


def median_of(values: list[int]) -> float:
    """সংখ্যাতালিকার median (জোড় সংখ্যায় মাঝের দুটির গড়)।"""
    if not values:
        raise ValueError("empty sample")
    return float(statistics.median(values))


def _measure_env() -> dict[str, str]:
    """বাংলা (#2567): subprocess `import core.main` করে — পুরনো root core/ নেই,
    pytest.ini-এর `pythonpath = . apps apps/core`-এর অনুরূপ path ইনজেক্ট ছাড়া
    CI-তে (PYTHONPATH শূন্য) প্রতিটি টার্গেট ModuleNotFoundError-এ fail-closed হয়।"""
    import os

    roots = [str(_REPO_ROOT), str(_REPO_ROOT / "apps"), str(_REPO_ROOT / "apps" / "core")]
    existing = os.environ.get("PYTHONPATH", "")
    paths = roots + ([existing] if existing else [])
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def measure_target_ms(target: str, trials: int, python: str | None = None) -> list[int]:
    """প্রতি ট্রায়ালে স্বতন্ত্র subprocess-এ টার্গেট ইম্পোর্টের CPU-ms ফেরত দেয়।

    বাংলা: subprocess argv স্ট্যাটিক তালিকা (shell=False) — টার্গেট নাম shell-এ
    যায় না; টার্গেট কোড-স্নিপেটে ইন্টারপোলেট হয় না, argv[1] হিসেবে যায়।
    """
    exe = python or sys.executable
    # বাংলা: #2373 CI-fix — pytest.ini-এর `pythonpath = . apps apps/core`-এর সমতায়
    # PYTHONPATH দিই, নইলে apps/* entry-point-এর ভেতরের absolute import (`from core…`)
    # রেপো-রুট থেকে খুঁজে পায় না এবং fail-closed হয়।
    py_path = os.pathsep.join(
        [str(_REPO_ROOT), str(_REPO_ROOT / "apps"), str(_REPO_ROOT / "apps" / "core")]
    )
    env = dict(os.environ)
    if env.get("PYTHONPATH"):
        py_path = py_path + os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = py_path
    samples: list[int] = []
    for _ in range(trials):
        proc = subprocess.run(  # nosec B603 B607 - static argv; target arrives via argv, not shell
            [exe, "-c", _MEASURE_SNIPPET, target],
            capture_output=True,
            text=True,
            timeout=TRIAL_TIMEOUT_S,
            check=False,
            cwd=str(_REPO_ROOT),
            env=_measure_env(),
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"টার্গেট ইম্পোর্ট ব্যর্থ ({target}): rc={proc.returncode} — fail-closed"
            )
        tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
        if not tail.lstrip("-").isdigit():
            raise RuntimeError(f"পরিমাপ আউটপুট অপাঠযোগ্য ({target}): {tail!r}")
        samples.append(int(tail))
    return samples


def verdict(median_ms: float, ceiling_ms: float) -> bool:
    """True = PASS (median ceiling-এর ভেতরে)।"""
    return median_ms <= ceiling_ms


def load_baseline(path: Path) -> dict[str, int]:
    """baseline থেকে {target: ceiling_ms} লোড করে; কাঠামো ভাঙলে ValueError।"""
    data = json.loads(path.read_text(encoding="utf-8"))
    targets = data.get("targets")
    if not isinstance(targets, dict) or not targets:
        raise ValueError("baseline-এ খালি/অনুপস্থিত targets")
    out: dict[str, int] = {}
    for name, ceiling in targets.items():
        if not isinstance(ceiling, int) or ceiling <= 0:
            raise ValueError(f"অবৈধ ceiling: {name}={ceiling!r}")
        out[str(name)] = ceiling
    return out


def write_baseline(path: Path, measured: dict[str, float], margin: float) -> dict[str, int]:
    """`--update-baseline`: ceiling = round(median × margin) — বৃদ্ধি/হ্রাস উভয়ই diff-এ দৃশ্যমান।"""
    ceilings = {
        name: max(1, round(ms * margin))
        for name, ms in sorted(measured.items())
    }
    payload = {
        "_meta": {
            "policy": "import-time ratchet (#1872 Phase 0) — ceiling = median CPU-ms × margin; shrink/bump শুধু এই ফাইল-ডিফ হিসেবে দৃশ্যমান",
            "unit": "cpu-ms",
            "trials": "median-of-3 (default)",
            "margin_on_update": margin,
        },
        "targets": ceilings,
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return ceilings


def run_gate(baseline_path: Path, trials: int, targets: list[str] | None,
             update_baseline: bool, margin: float, as_json: bool) -> int:
    if not baseline_path.is_file() and not update_baseline:
        print(f"::error::import-time baseline নেই: {baseline_path} — fail-closed", file=sys.stderr)
        return 2
    if not baseline_path.is_file():
        # বাংলা: প্রথম চালানো — ডিফল্ট টার্গেট থেকে বেসলাইন bootstrap (contract_fuzz_guard-এর ধাঁচ)।
        ceilings: dict[str, int] = {}
    else:
        try:
            ceilings = load_baseline(baseline_path)
        except (ValueError, json.JSONDecodeError) as exc:
            print(f"::error::baseline পাঠযোগ্য নয় ({exc}) — fail-closed", file=sys.stderr)
            return 2
    if update_baseline and not targets:
        selected = sorted(set(ceilings) | set(DEFAULT_TARGETS))
    else:
        selected = targets or sorted(ceilings)
    unknown = [t for t in selected if t not in ceilings and not update_baseline]
    if unknown:
        print(f"::error::baseline-এ অনুপস্থিত টার্গেট: {unknown} — আগে --update-baseline চালান", file=sys.stderr)
        return 2

    rows: list[dict] = []
    failed = False
    measured: dict[str, float] = {}
    for target in selected:
        try:
            samples = measure_target_ms(target, trials)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            print(f"::error::{target}: {exc}", file=sys.stderr)
            failed = True
            rows.append({"target": target, "status": "error", "detail": str(exc)})
            continue
        med = median_of(samples)
        measured[target] = med
        ceiling = ceilings.get(target)
        ok = True if ceiling is None else verdict(med, ceiling)
        rows.append({
            "target": target,
            "median_ms": med,
            "ceiling_ms": ceiling,
            "trials_ms": samples,
            "status": "ok" if ok else "over",
        })
        if not ok:
            failed = True

    if update_baseline and measured:
        new_ceilings = write_baseline(baseline_path, measured, margin)
        print(f"::notice::import-time baseline আপডেট: {new_ceilings}")
        return 0

    if as_json:
        print(json.dumps({"rows": rows, "pass": not failed}, ensure_ascii=False, indent=2))
    else:
        for row in rows:
            if row["status"] == "error":
                print(f"{row['target']}: ERROR {row['detail']}")
            else:
                print(
                    f"{row['target']}: median={row['median_ms']}ms "
                    f"ceiling={row['ceiling_ms']}ms trials={row['trials_ms']}"
                )
    if failed:
        print("::error::import-time ratchet: ceiling অতিক্রম বা পরিমাপ ব্যর্থ — ভারী টপ-লেভেল ইম্পোর্ট সরান বা ইচ্ছাকৃতভাবে --update-baseline (diff দৃশ্যমান)", file=sys.stderr)
        return 1
    print("::notice::import-time ratchet OK")
    return 0

def _expect(condition: object, message: str = "self-test check failed") -> None:
    """`assert`-এর বিকল্প: `python -O` assert মুছে দেয়, ফলে self-test ফাঁকা-পাস করত (bandit B101)।"""
    if not condition:
        raise AssertionError(message)


def self_test() -> int:
    """hermetic: median/verdict/baseline-সিরিয়ালাইজ যুক্তি — কোনো টার্গেট ইম্পোর্ট নয়।"""
    _expect(median_of([10, 20, 30]) == 20)
    _expect(median_of([10, 20]) == 15)
    _expect(verdict(20.0, 20.0) and verdict(19.9, 20.0) and not verdict(20.1, 20.0))
    # বাংলা: নির্দিষ্ট /tmp পথ নয় (B108 — symlink/race); প্রতি রানে আলাদা অস্থায়ী ডিরেক্টরি।
    with tempfile.TemporaryDirectory(prefix="import-time-selftest-") as tmpdir:
        tmp = Path(tmpdir) / "import-time-selftest.json"
        written = write_baseline(tmp, {"demo.mod": 100.0}, UPDATE_MARGIN)
        _expect(written == {"demo.mod": 250})
        _expect(load_baseline(tmp) == {"demo.mod": 250})
    print("import-time self-test OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--targets", nargs="*", default=None)
    parser.add_argument("--update-baseline", action="store_true")
    parser.add_argument("--margin", type=float, default=UPDATE_MARGIN)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    if args.trials < 1:
        print("::error::--trials কমপক্ষে 1 হতে হবে", file=sys.stderr)
        return 2
    return run_gate(args.baseline, args.trials, args.targets, args.update_baseline,
                    args.margin, args.json)


if __name__ == "__main__":
    raise SystemExit(main())
