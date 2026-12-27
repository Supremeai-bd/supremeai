"""tests/ci/test_runtime_version_guard.py — P0-২: CI আর প্রোডাকশন একই Python-এ।

বাংলা: অডিট ২০২৬-১২-০৯-এ দেখা গেল — `core/Dockerfile` `python:3.12-slim`, অথচ
৩৬টি CI জব (و `setup-backend`/`python-setup` composite action-এর ডিফল্ট) ছিল
**3.11**-এ। ফলে টেস্ট হতো এক ইন্টারপ্রিটারে, ডিপ্লয় হতো আরেকটায়:

* 3.12-এ ভাঙা কোড CI-তে সবুজ → প্রোডাকশনে গিয়ে ভাঙে (ভুয়া-সবুজ);
* 3.12-এ ঠিক থাকা কোড 3.11-এ লাল → ভুল জায়গায় খোঁজা (ভুয়া-লাল)।

গার্ডটি canonical ভার্সন নেয় **প্রোডাকশন ইমেজ থেকেই** (SSOT), তারপর সব
workflow/action/pyproject পিন মেলায়। এই টেস্টগুলো সাতটি আচরণ পিন করে:
১. বাস্তব tree সবুজ; ২. Dockerfile না থাকলে fail-closed; ৩. এক পিন পিছিয়ে গেলে
ধরা পড়ে; ৪. Poetry-র minimum constraint ভুলভাবে লাল হয় না (কম হলে নোট, বেশি হলে
লাল); ৫. mypy-র python_version ঠিক থাকতে হবে; ৬. রোস্টারে wired; ৭. ডকে
লেখা আছে।
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "ops" / "ci" / "runtime_version_guard.py"


def _run(*args: str, cwd: Path = REPO_ROOT, script: Path | None = None):
    return subprocess.run(
        [sys.executable, str(script or SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _fixture(
    tmp_path: Path,
    docker: str = "3.12",
    pins: dict[str, str] | None = None,
    poetry: str = "^3.11",
    mypy: str = "3.12",
) -> Path:
    """ছোট নকল রেপো — গার্ডের সিদ্ধান্ত যাচাইয়ের জন্য।"""
    repo = tmp_path / "repo"
    (repo / "apps" / "core").mkdir(parents=True)
    (repo / "scripts" / "ci").mkdir(parents=True)
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "actions" / "setup-backend").mkdir(parents=True)
    (repo / "ops" / "ci").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "ops" / "ci" / "runtime_version_guard.py")
    (repo / "apps" / "core" / "Dockerfile").write_text(
        f"FROM python:{docker}-slim\n", encoding="utf-8"
    )
    # C2 (#2076): CI-এর একমাত্র উৎস — গার্ড এটিকে Dockerfile-এর সাথে মেলায়।
    (repo / ".python-version").write_text(f"{docker}\n", encoding="utf-8")
    (repo / "apps" / "core" / "pyproject.toml").write_text(
        f'[tool.poetry]\npython = "{poetry}"\n\n[tool.mypy]\npython_version = "{mypy}"\n',
        encoding="utf-8",
    )
    for rel, version in (pins or {".github/workflows/ci.yml": "3.12"}).items():
        (repo / rel).write_text(
            f"jobs:\n  t:\n    steps:\n      - with:\n          python-version: '{version}'\n",
            encoding="utf-8",
        )
    return repo


def test_real_tree_is_green() -> None:
    result = _run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout


def test_canonical_comes_from_the_production_image_not_from_ci() -> None:
    """SSOT = Dockerfile। CI-কে SSOT বানালে প্রোডাকশন-বিচ্যুতি চিরকালীন হয়ে যেত।"""
    text = SCRIPT.read_text(encoding="utf-8")
    assert "FROM" in text and "Dockerfile" in text
    report = _run("--report")
    assert report.returncode == 0
    assert "canonical (apps/core/Dockerfile): 3.12" in report.stdout


def test_missing_dockerfile_fails_closed(tmp_path: Path) -> None:
    repo = _fixture(tmp_path)
    (repo / "apps" / "core" / "Dockerfile").unlink()
    result = _run(cwd=repo, script=repo / "ops" / "ci" / "runtime_version_guard.py")
    assert result.returncode == 2, result.stdout + result.stderr


def test_a_single_stale_workflow_pin_is_caught(tmp_path: Path) -> None:
    """আসল রিগ্রেশন-শেপ: ৫৯টি ঠিক, ১টি 3.11 — গার্ডকে সেটিই ধরতে হবে।"""
    repo = _fixture(
        tmp_path,
        pins={
            ".github/workflows/ci.yml": "3.12",
            ".github/workflows/stale.yml": "3.11",
        },
    )
    result = _run(cwd=repo, script=repo / "ops" / "ci" / "runtime_version_guard.py")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "stale.yml" in result.stderr
    assert "3.11 != 3.12" in result.stderr


def test_action_default_pin_is_covered(tmp_path: Path) -> None:
    """composite action-এর `default: '3.11'` — সবচেয়ে সহজে চোখ এড়ানো জায়গা।"""
    repo = _fixture(tmp_path)
    action = repo / ".github" / "actions" / "setup-backend" / "action.yml"
    action.write_text(
        "inputs:\n  python-version:\n    default: '3.11'\n", encoding="utf-8"
    )
    result = _run(cwd=repo, script=repo / "ops" / "ci" / "runtime_version_guard.py")
    assert result.returncode == 1
    assert "setup-backend/action.yml" in result.stderr


def test_poetry_minimum_below_canonical_is_a_note_not_a_failure(tmp_path: Path) -> None:
    """`python = "^3.11"` মানে ">=3.11" — 3.12 এই ব্যাপ্তিতে বৈধ, তাই লাল নয়।"""
    repo = _fixture(tmp_path, poetry="^3.11")
    result = _run(cwd=repo, script=repo / "ops" / "ci" / "runtime_version_guard.py")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "minimum" in result.stdout


def test_poetry_minimum_above_canonical_fails(tmp_path: Path) -> None:
    """`python = "^3.13"` হলে CI/ডকার যা চালায় তা constraint-এ অবৈধ — লাল।"""
    repo = _fixture(tmp_path, poetry="^3.13")
    result = _run(cwd=repo, script=repo / "ops" / "ci" / "runtime_version_guard.py")
    assert result.returncode == 1
    assert "3.13" in result.stderr


def test_mypy_target_must_match_exactly(tmp_path: Path) -> None:
    """mypy-র python_version ভুল হলে 3.12-এর stdlib সিগনেচার ধরা পড়ে না।"""
    repo = _fixture(tmp_path, mypy="3.11")
    result = _run(cwd=repo, script=repo / "ops" / "ci" / "runtime_version_guard.py")
    assert result.returncode == 1
    assert "mypy" in result.stderr


def test_zero_pins_fails_closed(tmp_path: Path) -> None:
    repo = _fixture(tmp_path)
    for path in (repo / ".github" / "workflows").glob("*.yml"):
        path.unlink()
    result = _run(cwd=repo, script=repo / "ops" / "ci" / "runtime_version_guard.py")
    assert result.returncode == 2, (
        "no pins at all means the globs are wrong, not that everything is fine"
    )


def test_missing_python_version_file_fails_closed(tmp_path: Path) -> None:
    """C2 (#2076): .python-version না থাকলে CI কোন ভার্সন পাবে না — fail-closed।"""
    repo = _fixture(tmp_path)
    (repo / ".python-version").unlink()
    result = _run(cwd=repo, script=repo / "ops" / "ci" / "runtime_version_guard.py")
    assert result.returncode == 2, result.stdout + result.stderr
    assert ".python-version" in result.stderr


def test_stale_python_version_file_is_caught(tmp_path: Path) -> None:
    """Dockerfile 3.12, কিন্তু .python-version 3.11 — গার্ডকে ধরতে হবে।"""
    repo = _fixture(tmp_path)
    (repo / ".python-version").write_text("3.11\n", encoding="utf-8")
    result = _run(cwd=repo, script=repo / "ops" / "ci" / "runtime_version_guard.py")
    assert result.returncode == 1, result.stdout + result.stderr
    assert ".python-version" in result.stderr
    assert "3.11 != 3.12" in result.stderr


def test_guard_is_wired_into_the_roster() -> None:
    roster = (REPO_ROOT / "ops" / "ci" / "run_all_guards.py").read_text(
        encoding="utf-8"
    )
    assert "runtime_version_guard.py" in roster


def test_every_workflow_pin_matches_the_dockerfile() -> None:
    """গার্ড ছাড়াই স্বাধীন যাচাই — workflow YAML পার্স করে।"""
    docker = (REPO_ROOT / "apps" / "core" / "Dockerfile").read_text(encoding="utf-8")
    canonical = re.search(
        r"^FROM\s+python:(\d+\.\d+)", docker, flags=re.MULTILINE
    ).group(1)
    pv = (REPO_ROOT / ".python-version").read_text(encoding="utf-8").strip()
    assert pv == canonical, f".python-version {pv} != Dockerfile {canonical}"
    offenders: list[str] = []
    for path in (REPO_ROOT / ".github" / "workflows").glob("*.yml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue
        env_version = (data.get("env") or {}).get("PYTHON_VERSION")
        if env_version and str(env_version) != canonical:
            offenders.append(f"{path.name} env.PYTHON_VERSION={env_version}")
        for job in (data.get("jobs") or {}).values():
            for step in job.get("steps", []):
                version = (step.get("with") or {}).get("python-version")
                if version and "${{" in str(version):
                    # `${{ env.PYTHON_VERSION }}` — env-পিন উপরে যাচাই হয়েছে
                    continue
                if version and str(version) != canonical:
                    offenders.append(
                        f"{path.name} {step.get('name') or step.get('uses')} -> {version}"
                    )
    assert offenders == [], f"Python version drift vs {canonical}: {offenders}"


def test_audit_doc_records_the_unification() -> None:
    doc = (REPO_ROOT / "docs" / "REPO_HEALTH_AUDIT_2026-12-09.md").read_text(
        encoding="utf-8"
    )
    assert "P0-২" in doc
    assert "runtime_version_guard" in doc
