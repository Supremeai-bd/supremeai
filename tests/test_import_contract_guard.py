"""import_contract_guard — the .importlinter boundary gate.

বাংলা: `.importlinter` ২০২৬-১০-২৮ থেকে tree-তে ছিল, কিন্তু `lint-imports`
কোথাও চলত না — ০টি workflow, ০টি roster entry। ফলে চারটি contract KEPT দেখালেও
সেগুলো কখনো enforced হয়নি। এই টেস্টটি exit-চুক্তিটা pin করে রাখে।
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "import_contract_guard.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def test_guard_exists_and_is_executable_by_python() -> None:
    assert SCRIPT.is_file()
    result = _run("--help")
    assert result.returncode == 0, (result.stdout + result.stderr)[-1000:]


def test_missing_engine_fails_closed_without_the_opt_in() -> None:
    """No import-linter installed => a non-zero exit, never a silent green.

    The guard probes for `lint-imports`; when the engine is absent it must
    refuse to report success. Exit 2 (not 1) matters: it says "I could not
    check", which a CI lane can treat differently from "contracts are broken".
    """
    # বাংলা (অডিট ২০২৬-১২-০৯): প্রোবটি আগে শুধু `PATH` দেখত, অথচ গার্ড নিজেই
    # `sys.executable`-এর পাশেও খোঁজে (`_engine`-এর দ্বিতীয় পথ)। ফলে venv-এ
    # ইঞ্জিন ইনস্টল থাকলেও টেস্ট ভাবত "নেই" → False failure। এখন দুটোই দেখি।
    import shutil

    sibling = Path(sys.executable).parent / "lint-imports"
    if shutil.which("lint-imports") or sibling.is_file():
        import pytest

        pytest.skip("engine is installed here; the missing-engine path is unreachable")

    result = _run("--check")
    assert result.returncode == 2, (result.stdout + result.stderr)[-1000:]


def test_allow_missing_engine_opts_out_explicitly() -> None:
    """Local runs can opt out, but only by saying so out loud.

    বাংলা (#2148): আগে ``--check`` সহ ডাকা হত — অথচ গার্ড ইচ্ছাকৃতভাবে CI-পথে
    (``--check``) opt-out মানে না (fail-closed, exit 2)। ইঞ্জিন-ছাড়া nightly env-এ
    তাই টেস্টটি লাল হত; লোকাল-পথ মানে ``--check`` ছাড়া।
    """
    result = _run("--allow-missing-engine")
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


def test_contracts_file_is_not_empty() -> None:
    """.importlinter with zero contracts would make the guard decorative again."""
    text = (ROOT / ".importlinter").read_text(encoding="utf-8")
    assert "[importlinter:contract:" in text


def test_guard_is_wired_into_the_roster() -> None:
    """A guard nobody runs is the exact failure this batch fixed."""
    roster = (ROOT / "scripts" / "ci" / "run_all_guards.py").read_text(encoding="utf-8")
    assert "import_contract_guard.py" in roster
