#!/usr/bin/env python3
"""manifest_parity_guard.py — তিন ম্যানিফেস্টের সমতা ও অঘোষিত-আমদানি র্যাচেট।

আচরণ (fail-closed):
    ``--check``          লঙ্ঘন পেলে exit 1।
    ``--self-test``      নিজের ভেতরের যুক্তি যাচাই করে (ফিক্সচার-ভিত্তিক), নেটওয়ার্ক ছোঁয় না।
    ``--write-baseline`` বর্তমান অঘোষিত-আমদানি সেট baseline-এ লেখে (সচেতন ঋণ)।
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:
    from ops.ci.manifest_parity_helpers import (
        DIST_TO_IMPORT,
        FIRST_PARTY_PACKAGES,
        _dist_name,
        import_names_for,
        is_downgrade,
        parse_lock,
        parse_pyproject,
        parse_requirements_txt,
        satisfies,
        scan_undeclared,
    )
except ImportError:
    from manifest_parity_helpers import (  # type: ignore[no-redef]
        DIST_TO_IMPORT,
        FIRST_PARTY_PACKAGES,
        _dist_name,
        import_names_for,
        is_downgrade,
        parse_lock,
        parse_pyproject,
        parse_requirements_txt,
        satisfies,
        scan_undeclared,
    )

__all__ = [
    "BASELINE",
    "DIST_TO_IMPORT",
    "FIRST_PARTY_PACKAGES",
    "PYPROJECT",
    "REQUIREMENTS_LOCK",
    "REQUIREMENTS_TXT",
    "Violations",
    "_dist_name",
    "evaluate",
    "import_names_for",
    "is_downgrade",
    "main",
    "parse_lock",
    "parse_pyproject",
    "parse_requirements_txt",
    "satisfies",
    "scan_undeclared",
    "self_test",
    "write_baseline",
]

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS_LOCK = Path("apps/core/requirements.lock")
REQUIREMENTS_TXT = Path("apps/core/requirements.txt")
PYPROJECT = Path("apps/core/pyproject.toml")
BASELINE = Path("config/ci/undeclared-deps-baseline.json")


@dataclass
class Violations:
    missing_from_lock: list[str] = field(default_factory=list)
    version_conflicts: list[str] = field(default_factory=list)
    undeclared_imports: dict[str, list[str]] = field(default_factory=dict)
    # বাংলা (P0-১ রিজেনারেশন-বিষ): lock রিজেনারেট করার সময় "বর্তমান lock-কে
    # constraint হিসেবে" দেওয়া হয়, নইলে uv খোলাখুলি নিচের ভার্সন বেছে নিতে পারে
    # (প্রমাণ: tenacity 9.2.1 → 9.1.4 — pydantic-ai-এর transitive দাবির কারণে)।
    # এমন downgrade **কখনোই baseline-এ যায় না**: কোড যা `tenacity>=9.2` দাবি করে
    # তার সাথে সাংঘর্ষিক, আর এটি সাইড-এফেক্টে নীরব নিরাপত্তা-ফাঁক তৈরি করে।
    downgrades: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return (
            len(self.missing_from_lock)
            + len(self.version_conflicts)
            + len(self.undeclared_imports)
            + len(self.downgrades)
        )


def _previous_lock_pins() -> dict[str, str] | None:
    """বেস-রেফ-এর lock পিন (ঐচ্ছিক) — `MANIFEST_PARITY_PREVIOUS_LOCK=<path>`।"""
    import os  # noqa: PLC0415 — শুধু এই ঐচ্ছিক চেকের জন্য

    raw = os.environ.get("MANIFEST_PARITY_PREVIOUS_LOCK")
    if not raw:
        return None
    path = Path(raw)
    if not path.is_file():
        return None
    pins, _ = parse_lock(path)
    return pins


def evaluate(root: Path = REPO_ROOT, baseline_path: Path | None = None) -> Violations:
    violations = Violations()
    lock_pins, _ = parse_lock(root / REQUIREMENTS_LOCK)
    poetry = parse_pyproject(root / PYPROJECT)

    declared_dists = set(lock_pins) | set(poetry)
    declared_import_heads = set(import_names_for(declared_dists).values())
    txt_names = parse_requirements_txt(root / REQUIREMENTS_TXT)
    declared_import_heads |= set(import_names_for(txt_names).values())

    baseline_file = baseline_path or (root / BASELINE)
    acknowledged: set[str] = set()
    accepted_missing: set[str] = set()
    accepted_conflicts: set[str] = set()
    if baseline_file.is_file():
        data = json.loads(baseline_file.read_text(encoding="utf-8"))
        acknowledged = {str(x) for x in data.get("undeclared_imports", [])}
        accepted_missing = {str(x) for x in data.get("missing_from_lock", [])}
        accepted_conflicts = {str(x) for x in data.get("accepted_version_conflicts", [])}

    for dist, spec in sorted(poetry.items()):
        if dist not in lock_pins:
            if dist not in accepted_missing:
                violations.missing_from_lock.append(dist)
        elif not satisfies(spec, lock_pins[dist]):
            conflict = f"{dist}: poetry {spec} vs lock =={lock_pins[dist]}"
            if conflict not in accepted_conflicts:
                violations.version_conflicts.append(conflict)

    previous = _previous_lock_pins()
    if previous:
        for dist, old_ver in sorted(previous.items()):
            new_ver = lock_pins.get(dist)
            if not new_ver or new_ver == old_ver:
                continue
            # বাংলা: stdlib-only তুলনা (`manifest_parity_helpers.is_downgrade`) — CI-তে
            # এই স্টেপ guard-dependency ইনস্টলের আগেই চলে, তাই `packaging` import ছিল
            # লুকানো ব্যর্থতা (2026-12-10-এ ঠিক সেই কারণেই লাল)।
            if is_downgrade(old_ver, new_ver):
                violations.downgrades.append(f"{dist}: {old_ver} → {new_ver} (lock downgraded)")

    undeclared = scan_undeclared(root, declared_import_heads, set(sys.stdlib_module_names))
    violations.undeclared_imports = {
        name: files for name, files in undeclared.items() if name not in acknowledged
    }
    return violations


def _print_report(v: Violations, limit: int = 25) -> None:
    if v.missing_from_lock:
        print(f"\n❌ poetry-তে আছে কিন্তু requirements.lock-এ নেই ({len(v.missing_from_lock)}):")
        for name in v.missing_from_lock[:limit]:
            print(f"   - {name}")
        if len(v.missing_from_lock) > limit:
            print(f"   … আরও {len(v.missing_from_lock) - limit}টি")
    if v.version_conflicts:
        print(f"\n❌ lock-পিন poetry-র রেঞ্জ লঙ্ঘন করছে ({len(v.version_conflicts)}):")
        for item in v.version_conflicts[:limit]:
            print(f"   - {item}")
    if v.downgrades:
        print(f"\n❌ lock-এ ভার্সন নিচে নেমেছে ({len(v.downgrades)}) — baseline-এ চলে যাবে না:")
        for item in v.downgrades[:limit]:
            print(f"   - {item}")
        print("   ঠিক: আগের lock-কে constraint দিয়ে রিজেনারেট করুন (হেডারে কমান্ড আছে)।")
    if v.undeclared_imports:
        print(f"\n❌ আমদানি করা কিন্তু ঘোষিত নয় এমন প্যাকেজ ({len(v.undeclared_imports)}):")
        for name, files in sorted(v.undeclared_imports.items(), key=lambda x: -len(x[1]))[:limit]:
            print(f"   - {name:26s} ({len(files)} ফাইল) e.g. {files[0]}")


def write_baseline(root: Path, path: Path) -> int:
    lock_pins, _ = parse_lock(root / REQUIREMENTS_LOCK)
    poetry = parse_pyproject(root / PYPROJECT)
    txt_names = parse_requirements_txt(root / REQUIREMENTS_TXT)
    declared = set(lock_pins) | set(poetry) | txt_names
    heads = set(import_names_for(declared).values())
    undeclared = scan_undeclared(root, heads, set(sys.stdlib_module_names))
    missing_from_lock = [d for d in sorted(poetry) if d not in lock_pins]
    version_conflicts = [
        f"{d}: poetry {spec} vs lock =={lock_pins[d]}"
        for d, spec in sorted(poetry.items())
        if d in lock_pins and not satisfies(spec, lock_pins[d])
    ]
    payload = {
        "_meta": {
            "purpose": "উদ্দেশ্যপ্রণোদিত ঋণ — এই এন্ট্রিগুলো কোডে আমদানি হয় বা poetry-তে ঘোষিত।",
            "regenerate": "python ops/ci/manifest_parity_guard.py --write-baseline",
        },
        "undeclared_imports": sorted(undeclared),
        "missing_from_lock": sorted(missing_from_lock),
        "accepted_version_conflicts": sorted(version_conflicts),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"📝 baseline লেখা হলো: {path} ({len(undeclared)} এন্ট্রি)")
    return 0


def self_test(as_json: bool = False) -> int:
    """গার্ডের যুক্তি ফিক্সচার দিয়ে যাচাই — রেপোর বর্তমান অবস্থার উপর নির্ভর করে না।"""
    failures: list[str] = []

    def check(label: str, condition: bool) -> None:
        if not condition:
            failures.append(label)

    check("caret allows patch", satisfies("^1.2.3", "1.2.9"))
    check("caret blocks major", not satisfies("^0.120.0", "2.10.0"))
    check("caret minor-zero allows patch", satisfies("^0.7.3", "0.7.9"))
    check("caret minor-zero blocks minor", not satisfies("^0.7.3", "0.8.0"))
    check("range allows inside", satisfies(">=1.84.0,<2.0.0", "1.90.0"))
    check("range blocks outside", not satisfies(">=1.84.0,<2.0.0", "2.1.0"))
    check("wildcard allows all", satisfies("*", "9.9.9"))
    check("exact allows equal", satisfies("==2.0.0", "2.0.0"))
    check("exact blocks other", not satisfies("==2.0.0", "2.0.1"))
    check("tilde keeps minor", not satisfies("~=1.2.0", "1.3.0"))
    check("dist name normalises extras", _dist_name("pillow[cffi]>=10") == "pillow")
    check("dist name keeps hyphen", _dist_name("google-cloud-storage>=2") == "google-cloud-storage")

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "apps" / "core" / "pkg").mkdir(parents=True)
        (root / "apps" / "core" / "requirements.lock").write_text("fastapi==0.100.0\n", encoding="utf-8")
        (root / "apps" / "core" / "requirements.txt").write_text("fastapi>=0.100\n", encoding="utf-8")
        (root / "apps" / "core" / "pyproject.toml").write_text(
            '[tool.poetry.dependencies]\npython = "^3.11"\nfastapi = "^0.100"\nmissing = "^1.0"\n',
            encoding="utf-8",
        )
        (root / "apps" / "core" / "pkg" / "mod.py").write_text(
            "import json\nimport fastapi\nimport mysterypkg\n"
            "def lazy():\n    import anothermystery\n",
            encoding="utf-8",
        )
        (root / "apps" / "core" / "pkg" / "conftest.py").write_text("import pytest\n", encoding="utf-8")
        v = evaluate(root, baseline_path=root / "no-baseline.json")
        check("detects poetry dep missing from lock", v.missing_from_lock == ["missing"])
        check("declared import is not flagged", "fastapi" not in v.undeclared_imports)
        check("lazy undeclared import is flagged", "anothermystery" in v.undeclared_imports)
        check("eager undeclared import is flagged", "mysterypkg" in v.undeclared_imports)
        check("conftest imports are ignored", "pytest" not in v.undeclared_imports)
        check("stdlib is never flagged", "json" not in v.undeclared_imports)

    dest = sys.stderr if as_json else sys.stdout
    if failures:
        print("SELF-TEST FAIL:", file=dest)
        for label in failures:
            print(f"   - {label}", file=dest)
        if as_json:
            print(json.dumps({"ok": False, "mode": "self-test", "failures": failures}, ensure_ascii=False, indent=2))
        return 1
    print("manifest_parity_guard self-test: OK (15 checks)", file=dest)
    if as_json:
        print(json.dumps({"ok": True, "mode": "self-test", "failures": []}, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="সমতা ও অঘোষিত-আমদানি যাচাই (ডিফল্ট)")
    parser.add_argument("--self-test", action="store_true", help="গার্ডের নিজের যুক্তি যাচাই")
    parser.add_argument("--write-baseline", action="store_true", help="baseline-এ লেখো")
    parser.add_argument("--baseline", default=None, help=f"বিকল্প baseline ফাইল (ডিফল্ট: {BASELINE})")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract; human লাইন stderr-এ)")
    args = parser.parse_args(argv)
    dest = sys.stderr if args.json else sys.stdout

    if args.self_test:
        return self_test(as_json=args.json)
    if args.write_baseline:
        target = Path(args.baseline) if args.baseline else REPO_ROOT / BASELINE
        if args.json:
            with contextlib.redirect_stdout(sys.stderr):
                rc = write_baseline(REPO_ROOT, target)
            print(json.dumps({"ok": rc == 0, "mode": "write-baseline", "path": str(target)}, ensure_ascii=False, indent=2))
            return rc
        return write_baseline(REPO_ROOT, target)

    baseline = Path(args.baseline) if args.baseline else None
    violations = evaluate(REPO_ROOT, baseline_path=baseline)
    if violations.total == 0:
        print("✅ manifest parity: lock ↔ pyproject ↔ আমদানি — সব মিলে আছে।", file=dest)
        if args.json:
            print(json.dumps({"ok": True, "mode": "check", "total": 0, "missing_from_lock": [], "version_conflicts": [], "downgrades": [], "undeclared_imports": {}}, ensure_ascii=False, indent=2))
        return 0

    if args.json:
        with contextlib.redirect_stdout(sys.stderr):
            _print_report(violations)
    else:
        _print_report(violations)
    print(
        f"\n❌ manifest parity guard: {violations.total} লঙ্ঘন "
        f"(lock-এ অনুপস্থিত {len(violations.missing_from_lock)}, "
        f"ভার্সন-সাংঘর্ষিক {len(violations.version_conflicts)}, "
        f"ডাউনগ্রেড {len(violations.downgrades)}, "
        f"অঘোষিত আমদানি {len(violations.undeclared_imports)})।",
        file=dest,
    )
    if args.json:
        print(json.dumps({
            "ok": False,
            "mode": "check",
            "total": violations.total,
            "missing_from_lock": list(violations.missing_from_lock),
            "version_conflicts": list(violations.version_conflicts),
            "downgrades": list(violations.downgrades),
            "undeclared_imports": {k: list(vf) for k, vf in violations.undeclared_imports.items()},
        }, ensure_ascii=False, indent=2))
    return 1


if __name__ == "__main__":
    sys.exit(main())
