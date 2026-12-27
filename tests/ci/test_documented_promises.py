"""tests/ci/test_documented_promises.py — P1-৭: ডকুমেন্ট যা দাবি করে, তা সত্যি হোক।

বাংলা: অডিট ২০২৬-১২-০৯-এ তিনটি "কাগজে-লেখা-আছে-কিন্তু-নেই" প্রতিশ্রুতি পাওয়া
গেল। পাঠটি একই: **প্রতিশ্রুতি কেউ মেশিনে যাচাই করত না**। তাই এখানে প্রতিটি
দাবিকে এক-একটি চেকের সাথে বেঁধে দেওয়া হচ্ছে — ভবিষ্যতে কেউ হয় দাবিটা বদলাবে,
নয় বাস্তবতা বদলাবে; দুটো আলাদা হয়ে গেলে এই ফাইল লাল হবে।

১. "CI installs from the lock" (`requirements-dev.txt` হেডার) + lockfile-guard-এর B1;
২. "fast-lint-syntax-preflight job freshness চেক করে" — এমন জব নেই, দাবিটি সরানো;
৩. `swarm_router`-এর "backwards-compatibility" দাবি — কোনো consumer নেই, তাই নয়;
৪. `core/pyproject.toml`-এর "CI শুধু 3.11-এ চলে" — এখন 3.12।
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_TXT = REPO_ROOT / "requirements-dev.txt"
DEV_LOCK = REPO_ROOT / "requirements-dev.lock"
PIPELINE = REPO_ROOT / ".github" / "workflows" / "unified-pipeline.yml"
LOCK_GUARD = REPO_ROOT / "ops" / "ci" / "lockfile_promise_guard.py"


def _steps(path: Path) -> list[dict]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [
        step
        for job in (data.get("jobs") or {}).values()
        for step in job.get("steps", [])
    ]


# ── ১. lock-প্রতিশ্রুতি ────────────────────────────────────────────────────
def test_pipeline_actually_installs_the_dev_lock() -> None:
    runs = "\n".join(step.get("run", "") for step in _steps(PIPELINE))
    assert "pip install --quiet -r requirements-dev.lock" in runs, (
        "requirements-dev.txt দাবি করে CI lock থেকে ইনস্টল করে; তা না হলে দাবিটি মিথ্যা"
    )


def test_header_no_longer_claims_a_job_that_does_not_exist() -> None:
    text = DEV_TXT.read_text(encoding="utf-8")
    assert "CI-enforced" not in text, (
        "এমন কোনো জব রেপোতে নেই; পুরনো মিথ্যা দাবিটি ফিরে এলে এখানেই ধরা পড়বে"
    )
    assert "NOT enforced" in text


def test_lockfile_guard_targets_a_file_that_exists() -> None:
    """গার্ডের লক্ষ্য ভুল ফাইল হলে সে চিরকাল SKIP করে — তাই পাথটাই যাচাই।"""
    from ops.ci import lockfile_promise_guard as guard  # noqa: PLC0415

    target = REPO_ROOT / guard.PIPELINE_REL
    assert target.is_file(), (
        f"lockfile guard targets a nonexistent file: {guard.PIPELINE_REL}"
    )


def test_lockfile_guard_reports_b1_as_enforced_not_skipped() -> None:
    result = subprocess.run(
        [sys.executable, str(LOCK_GUARD)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output[-2000:]
    assert "B1 PASS (enforced)" in output, output[-2000:]
    assert "B1 SKIP" not in output


def test_dev_lock_pins_are_skew_free_against_the_txt() -> None:
    """txt-এর প্রতিটি direct pin lock-এ **একই ভার্সনে** থাকতে হবে (অফলাইন চেক)।"""
    txt_pins = dict(
        re.findall(
            r"^([A-Za-z0-9_.\-]+)==([^\s#]+)$",
            DEV_TXT.read_text(encoding="utf-8"),
            re.MULTILINE,
        )
    )
    assert txt_pins, "requirements-dev.txt-এ কোনো pin পাওয়া গেল না"
    lock_text = DEV_LOCK.read_text(encoding="utf-8")
    for name, version in txt_pins.items():
        assert re.search(
            rf"^{re.escape(name)}=={re.escape(version)}$", lock_text, re.MULTILINE
        ), f"{name}=={version} txt-এ আছে কিন্তু lock-এ নেই/ভিন্ন — lock পুরনো"


# ── ২. swarm_router "backwards-compatibility" ──────────────────────────────
def test_swarm_router_placeholder_does_not_claim_compatibility() -> None:
    routes_init = (REPO_ROOT / "apps" / "core" / "api" / "routes" / "__init__.py").read_text(
        encoding="utf-8"
    )
    assert "kept for backwards-compatibility" not in routes_init
    assert "swarm_router" in routes_init


def test_swarm_router_has_no_consumers() -> None:
    """যদি সত্যিই কেউ ব্যবহার করত, তাহলে নীরব `None`-এর বদলে deprecation দরকার।"""
    offenders = [
        p.relative_to(REPO_ROOT).as_posix()
        for p in REPO_ROOT.rglob("*.py")
        if "__pycache__" not in p.parts
        and p.name not in {"__init__.py", Path(__file__).name}
        and "swarm_router" in p.read_text(encoding="utf-8", errors="replace")
    ]
    assert offenders == [], (
        f"swarm_router এখন ব্যবহৃত হচ্ছে — placeholder-নোটটি বদলাতে হবে: {offenders}"
    )


# ── ৩. pyproject-এর কাছে দেওয়া বাস্তবতা ───────────────────────────────────
def test_pyproject_no_longer_claims_ci_runs_311() -> None:
    text = (REPO_ROOT / "apps" / "core" / "pyproject.toml").read_text(encoding="utf-8")
    assert "CI বাস্তবে শুধু Python 3.11" not in text
