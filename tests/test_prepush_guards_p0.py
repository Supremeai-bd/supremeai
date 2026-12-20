"""Pre-push guard additions (Issue #996 P0.2/P0.3): sure-hit security pre-pass and
warning-only hardcoded-date guard. Both are changed-file tools used by the pre-push
hook and carry --self-test for the roster; unit tests here cover the API surface,
the public pipeline parity patch ships the same policy to supremeai-public."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo-root import path, one-liner

from scripts.ci import security_pattern_prepass as prepass
from scripts.ci import test_date_guard as date_guard


def _write(tmp_path: Path, name: str, text: str) -> Path:
    target = tmp_path / name
    target.write_text(text, encoding="utf-8")
    return target


def test_security_prepass_flags_only_sure_hits(tmp_path: Path) -> None:
    bad = _write(tmp_path, "widget.ts", "el.innerHTML = '<script>x</script>';\nconst v = decodeURIComponent(decodeURIComponent(q));\n")
    safe = _write(tmp_path, "safe.ts", "const s = '<\\/script>';\nconst n = decodeURIComponent(q);\n")
    hits = prepass.scan_file(bad)
    assert {name for name, _ in hits} == {"unescaped-script-closer", "double-unescape"}
    assert prepass.scan_file(safe) == []
    assert prepass.scan_file(_write(tmp_path, "note.md", "<script>x</script>")) == []  # non-JS/TS


def test_security_prepass_cli_blocks_and_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = _write(tmp_path, "a.ts", "decodeURIComponent(decodeURIComponent(q))")
    assert prepass.main(["--files", str(bad)]) == 1
    assert "sure-hit" in capsys.readouterr().out
    assert prepass.main(["--files", str(_write(tmp_path, "b.ts", "const ok = 1;"))]) == 0


def test_date_guard_flags_aged_fixture_only(tmp_path: Path) -> None:
    old = _write(tmp_path, "queue.test.tsx", "const t = '2024-01-01T10:00:00Z';\nconst near = '2026-11-20T00:00:00Z';\n")
    hits = date_guard.scan_file(old, "2026-11-29")
    assert len(hits) == 1 and hits[0][1] == "2024-01-01"
    non_test = _write(tmp_path, "queue.tsx", "const t = '2024-01-01T10:00:00Z';\n")
    assert date_guard.scan_file(non_test, "2026-11-29") == []


def test_date_guard_is_advisory_even_with_hits(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """বাংলা মন্তব্য: warning-only চুক্তি — মিল থাকলেও exit 0 (কখনো ব্লক নয়)।"""
    old = _write(tmp_path, "old.test.ts", "const t = '2020-05-05T00:00:00Z';")
    assert date_guard.main(["--files", str(old)]) == 0
    captured = capsys.readouterr().out
    assert "::warning" in captured and "advisory only" in captured


def test_hook_has_new_sections_and_freshness_is_warning_only() -> None:
    """বাংলা মন্তব্য: hook advisory freshness চালায়; automatic rebase কখনো নয়।"""
    hook = Path(".githooks/pre-push").read_text(encoding="utf-8")
    assert "security_pattern_prepass.py" in hook
    assert "test_date_guard.py" in hook
    assert "edge-gateway" in hook and "typecheck" in hook and "vitest" in hook
    assert "pr_branch_freshness.py" in hook
    assert "SUPREMEAI_AUTOREBASE" not in hook
    assert "git rebase" not in hook
    shared_hook = Path("scripts/pre_push_shared.sh").read_text(encoding="utf-8")
    assert "pr_branch_freshness.py" in shared_hook
    assert "git rev-list --count HEAD..origin/main" not in shared_hook
    assert "git rebase" not in shared_hook


def test_pipeline_has_edge_gateway_gate() -> None:
    """বাংলা মন্তব্য: PR-পাইপলাইনে edge-gateway গেট জব — typecheck + vitest।

    বাংলা (#2436): edge-gateway লেন unified-pipeline থেকে ci-pr.yml-এ সরেছে
    (``edge-gateway:`` job) — গার্ড এখন সেটিকেই পড়ে।
    """
    pipeline = Path(".github/workflows/ci-pr.yml").read_text(encoding="utf-8")
    assert "edge-gateway:" in pipeline
    assert "npm run typecheck" in pipeline
    assert "npm test" in pipeline
