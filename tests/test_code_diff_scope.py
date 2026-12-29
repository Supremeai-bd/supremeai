"""code_diff_scope — which files a change touched (Batch 4).

বাংলা: new_code_budget_guard নিজেই ৩০০-লাইন সীমা ছাড়িয়েছিল, তাই diff/scope
যন্ত্রাংশ এখানে সরানো হয়। এখানকার সবচেয়ে গুরুত্বপূর্ণ আচরণ: **untracked ফাইলও
scope-এ** — নাহলে agent commit-এর আগে ৪০০-লাইন ফাইল রেখে "PASS" শুনে যাবে।
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops" / "ci"))

import code_diff_scope as cds  # noqa: E402


def test_code_suffixes_cover_the_shipped_languages() -> None:
    for suffix in (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
        assert suffix in cds.CODE_SUFFIXES


def test_migrations_and_mirror_are_out_of_scope() -> None:
    """Immutable history and the vendored mirror must never be ratcheted."""
    assert not cds.is_tracked_path("apps/core/alembic_migrations/versions/x.py")
    assert not cds.is_tracked_path("public-mirror/src/components/A.tsx")


def test_generated_and_minified_artifacts_are_out_of_scope() -> None:
    for path in (
        "frontend/dist/app.min.js",
        "apps/core/protos/service_pb2.py",
        "types/api.d.ts",
    ):
        assert not cds.is_tracked_path(path), path


def test_normal_source_is_in_scope() -> None:
    assert cds.is_tracked_path("apps/gateway/service/app.py")
    assert cds.is_tracked_path("ops/ci/run_all_guards.py")


def test_non_code_files_are_out_of_scope() -> None:
    assert not cds.is_tracked_path("docs/INDEX.md")
    assert not cds.is_tracked_path("package.json")


def test_line_count_matches_a_real_file(tmp_path) -> None:
    target = tmp_path / "x.py"
    target.write_text("a = 1\nb = 2\n", encoding="utf-8")
    assert cds.line_count(target.read_text(encoding="utf-8")) == 2


def test_longest_function_detects_a_long_python_function(tmp_path) -> None:
    body = "def short():\n    pass\n\n\ndef long_one():\n" + "    pass\n" * 130
    span, name = cds.longest_function_lines(body, ".py")
    assert name == "long_one" and span > 120


def test_longest_function_reports_nothing_for_non_python() -> None:
    """TS/JS function length is not implemented — say so, never guess."""
    assert cds.longest_function_lines("function f(){}\n", ".ts") == (0, "")


def test_longest_function_survives_a_syntax_error() -> None:
    span, name = cds.longest_function_lines("def broken(:\n", ".py")
    assert (span, name) == (0, "")


def test_default_base_ref_prefers_the_github_base_ref(monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_BASE_REF", "main")
    assert cds.default_base_ref() == "origin/main"


def test_collect_is_hermetic_in_a_temp_repo(tmp_path) -> None:
    """Untracked files must be reported, or a local run can pass while a
    400-line file sits on disk unwritten to git."""
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True,
                       capture_output=True, text=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "committed.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "init")
    (tmp_path / "brand_new.py").write_text("y = 2\n", encoding="utf-8")

    added, modified, base_sizes, head_sizes = cds.collect("HEAD", root=tmp_path)
    assert "brand_new.py" in added
    assert head_sizes["brand_new.py"] == 1


@pytest.mark.parametrize("missing", ["base", "head"])
def test_missing_changed_file_evidence_fails_closed(tmp_path, monkeypatch, missing):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True,
                       capture_output=True, text=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    target = tmp_path / "module.py"
    target.write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "base")
    target.write_text("x = 2\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "change")
    if missing == "head":
        target.unlink()
    else:
        monkeypatch.setattr(cds, "_read_at", lambda *args, **kwargs: None)

    with pytest.raises(RuntimeError, match=f"missing {missing} evidence"):
        cds.collect("HEAD~1", root=tmp_path)


def test_dot_directories_are_measured_not_silently_zero(tmp_path) -> None:
    """বাংলা (P4): `lstrip("./")` আগে `.github/x.py`-কে `github/x.py` বানাত — ফাইল না পেয়ে 0 লাইন।"""
    assert cds._norm("./.github/scripts/x.py") == ".github/scripts/x.py"
    assert cds._norm(".github\\scripts\\x.py") == ".github/scripts/x.py"

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "seed.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "init")
    (tmp_path / ".github" / "scripts").mkdir(parents=True)
    (tmp_path / ".github" / "scripts" / "gate.py").write_text("y = 2\n" * 7, encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "dot dir")
    added, _, _, head_sizes = cds.collect("HEAD~1", root=tmp_path)
    assert added == [".github/scripts/gate.py"] and head_sizes[".github/scripts/gate.py"] == 7
