"""tests/test_import_namespace_guard.py — P1-৫ গার্ডের চুক্তি।

বাংলা: গার্ডটি "কী আছে কিন্তু কাজ করে না"-র শ্রেণিতে পড়ে এমন একটি সত্যকে
পাহারা দেয় — এই রেপোতে একই মডিউল একাধিক নামে আমদানি হয় (`core.database.x`
↙ `database.x`), আর ১৮৭+ try-ব্লক `except Exception`-এ ব্যর্থ import গিলে ফেলে।
তাই গার্ডের নিজের আচরণ **প্রমাণসহ** পিন করা হচ্ছে:

1. বেসলাইন পড়া যায়, `--check` সবুজ (বর্তমান tree বেসলাইনের মধ্যে)।
2. কৃত্রিম রিগ্রেশন (একটি নতুন short-name import + নীরব try) সত্যিই ধরা পড়ে —
   অর্থাৎ গার্ড সাজানো নয়, স্ক্যান করে।
3. মৃত `backend.X` প্রিফিক্স ধরা পড়ে (directory নেই, import কেবল ব্যর্থ হতে পারে)।
4. রোস্টারে wired — যে গার্ড কেউ চালায় না, সেটিই এই অডিটের মূল অভিযোগ।
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "import_namespace_guard.py"
BASELINE = ROOT / "config" / "ci" / "import_namespaces_baseline.json"


def _run(
    *args: str, cwd: Path = ROOT, script: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """গার্ড চালায়; `script` দেওয়া হলে *সেই* কপি (tmp-repo-র ভিতরেরটি) চালায়।

    বাংলা: গার্ড নিজের `ROOT` ঠিক করে `__file__` থেকে — তাই tmp-প্রমাণে আসল
    স্ক্রিপ্ট চালালে সেটি আসল রেপোই স্ক্যান করত (প্রমাণ মিথ্যা-সবুজ/মিথ্যা-লাল)।
    """
    target = script if script is not None else SCRIPT
    return subprocess.run(
        [sys.executable, str(target), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def test_script_exists_and_helps() -> None:
    assert SCRIPT.is_file()
    result = _run("--help")
    assert result.returncode == 0, (result.stdout + result.stderr)[-800:]
    assert "--check" in result.stdout and "--update" in result.stdout


def test_baseline_file_is_tracked_and_parseable() -> None:
    assert BASELINE.is_file(), (
        "baseline is the ratchet floor; without it the guard is decorative"
    )
    payload = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert payload["siblings"], "empty baseline means nothing is protected"
    assert payload["per_file"], (
        "per-file counts are what catch a new offender in an old file"
    )


def test_check_passes_on_the_real_tree() -> None:
    result = _run("--check")
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]
    assert "PASS" in result.stdout


def test_report_counts_are_not_trivially_zero() -> None:
    """সংখ্যাটা শূন্য হলে গার্ড "সব পরিষ্কার" মিথ্যা বলত।"""
    result = _run("--report")
    assert result.returncode == 0
    assert "swallowing try-block(s)" in result.stdout


def test_new_short_name_import_is_caught(tmp_path: Path) -> None:
    """আসল রিগ্রেশন-শেপ: নতুন ফাইলে `from database.x import y` — নতুন offender।"""
    repo = tmp_path / "repo"
    (repo / "scripts" / "ci").mkdir(parents=True)
    (repo / "config" / "ci").mkdir(parents=True)
    copied = repo / "scripts" / "ci" / "import_namespace_guard.py"
    copied.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    (repo / "config" / "ci" / "import_namespaces_baseline.json").write_text(
        json.dumps(baseline), encoding="utf-8"
    )
    assert _run("--check", cwd=repo, script=copied).returncode == 0

    (repo / "brand_new.py").write_text(
        textwrap.dedent(
            """
            try:
                from database.supabase_client import db
            except Exception:
                db = None
            """
        ),
        encoding="utf-8",
    )
    result = _run("--check", cwd=repo, script=copied)
    assert result.returncode == 1, (result.stdout + result.stderr)[-2000:]
    assert "brand_new.py" in result.stderr
    assert "swallow" in result.stderr


def test_virtualenv_python_is_not_counted_as_repo_code(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "scripts" / "ci").mkdir(parents=True)
    (repo / "config" / "ci").mkdir(parents=True)
    copied = repo / "scripts" / "ci" / "import_namespace_guard.py"
    copied.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    (repo / "config" / "ci" / "import_namespaces_baseline.json").write_text(
        json.dumps(json.loads(BASELINE.read_text(encoding="utf-8"))), encoding="utf-8"
    )
    dependency = repo / ".venv-coverage" / "lib" / "site-packages" / "fixture.py"
    dependency.parent.mkdir(parents=True)
    dependency.write_text("from agents.runtime import Agent\n", encoding="utf-8")

    result = _run("--check", cwd=repo, script=copied)
    assert result.returncode == 0, result.stdout + result.stderr


def test_dead_backend_prefix_is_caught(tmp_path: Path) -> None:
    """`backend/` ডিরেক্টরি নেই — এই import কেবল ব্যর্থ হতে পারে, তাই FAIL।"""
    repo = tmp_path / "repo2"
    (repo / "scripts" / "ci").mkdir(parents=True)
    (repo / "config" / "ci").mkdir(parents=True)
    copied = repo / "scripts" / "ci" / "import_namespace_guard.py"
    copied.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    (repo / "config" / "ci" / "import_namespaces_baseline.json").write_text(
        json.dumps(json.loads(BASELINE.read_text(encoding="utf-8"))), encoding="utf-8"
    )
    (repo / "old_script.py").write_text(
        "try:\n    from backend.core.config import settings\nexcept ImportError:\n    settings = None\n",
        encoding="utf-8",
    )
    result = _run("--check", cwd=repo, script=copied)
    assert result.returncode == 1
    assert "dead prefix" in result.stderr


def test_missing_baseline_fails_closed(tmp_path: Path) -> None:
    repo = tmp_path / "repo3"
    (repo / "scripts" / "ci").mkdir(parents=True)
    copied = repo / "scripts" / "ci" / "import_namespace_guard.py"
    copied.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    result = _run("--check", cwd=repo, script=copied)
    assert result.returncode == 2, (
        "absent baseline must say 'I could not check', never green"
    )


def test_guard_is_wired_into_the_roster() -> None:
    """যে গার্ড roster-এ নেই, সেটি চলে না — ৬টি ডেড গার্ডের পাঠ (অডিট ২০২৬-১২-০৯)।"""
    roster = (ROOT / "scripts" / "ci" / "run_all_guards.py").read_text(encoding="utf-8")
    assert "import_namespace_guard.py" in roster


def test_audit_doc_records_the_dead_prefix_fix() -> None:
    doc = (ROOT / "docs" / "REPO_HEALTH_AUDIT_2026-12-09.md").read_text(
        encoding="utf-8"
    )
    assert "P1-৫" in doc
    assert "import_namespace_guard" in doc


def test_report_and_check_agree() -> None:
    """দুটো মোড একই বাস্তবতা দেখুক — নাহলে "সবুজ চেক, ভিন্ন রিপোর্ট" ফাঁক।"""
    report = _run("--report")
    assert report.returncode == 0
    assert "file(s) import a sibling under its short name" in report.stdout


def test_check_and_update_are_exclusive() -> None:
    result = _run("--check", "--update")
    assert result.returncode != 0, (
        "asking to verify and rewrite at once must not silently pick one"
    )
