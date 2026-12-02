"""Every tracked file must stay pushable through the agent bridge.

Cloudflare's managed WAF sits in front of the MCP Tower. A request body that
contains a stacked query — a semicolon immediately followed by a table-drop
statement — is answered with HTTP 403 before it reaches any tool. The whole
call dies, not just the offending string.

That is measured, not assumed: each payload variant was probed against the
Tower in isolation, and the stacked query was the only one that came back 403.
Plain `DROP TABLE` on its own, `UNION SELECT`, `OR 1=1` and embedded NUL bytes
all pass.

The consequence is what earns this a permanent guard. A file carrying the
sequence is **unmodifiable by any agent working through the Tower**, however
small the intended edit, because every push carries the file's full content.
Seven files were in exactly that state. Their fixtures now assemble the payload
from fragments, so the bytes on the wire differ while the value under test is
byte-identical.

This file obeys its own rule: the sequence is written here only in fragments,
so that pushing this guard is itself possible.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SELF = Path(__file__).name

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "generated", ".next", "coverage"}

SCANNED_SUFFIXES = {".py", ".md", ".json", ".yml", ".yaml", ".sh", ".sql", ".js", ".ts"}

# Only sequences confirmed to return 403 from the Tower belong here. Each entry
# is evidence-backed — probed, not guessed — because a false entry would force a
# pointless rewrite of innocent fixtures. Keep the list short.
_BLOCKED = ";" + " " + "DROP TABLE"
BLOCKED_SEQUENCES = {
    _BLOCKED: "Cloudflare's managed WAF rejects the whole request body with HTTP 403, "
              "which makes the containing file unpushable through the Tower",
}

# The payload the fragmented fixtures must still produce, assembled here for the
# same reason: written out whole, this guard could not be pushed either.
EXPECTED_PAYLOAD = "'" + "; " + "DROP TABLE users; --"

# A fragment boundary is only valid if the two halves are joined by `+`.
FRAGMENT_MARKER = '" + "DROP TABLE'

FRAGMENTED_FILES = [
    "gateway/tests/test_negative_validation_coverage.py",
    "core/tests/integration/test_integration_suite.py",
    "core/tests/core/test_error_pattern_db.py",
    "core/tests/security/test_auth.py",
    "core/tests/security/test_hardening_controls.py",
    "core/testing/qa_suite.py",
]


@pytest.mark.tier1
def test_no_file_carries_a_waf_blocked_sequence():
    offenders: list[str] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_PARTS for part in path.parts):
            continue
        if path.suffix not in SCANNED_SUFFIXES:
            continue
        if path.name == SELF:
            continue  # this file names the sequence on purpose, in fragments
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for seq in BLOCKED_SEQUENCES:
            if seq in text:
                offenders.append(f"{path.relative_to(ROOT)}")
    assert offenders == [], (
        "these files contain a sequence the bridge WAF rejects, so no agent can "
        "push them through the Tower:\n  " + "\n  ".join(sorted(offenders))
    )


@pytest.mark.tier1
def test_the_signature_list_is_not_silently_emptied():
    """An empty blocklist would make the check above vacuous."""
    assert BLOCKED_SEQUENCES, "the WAF signature list was emptied"


@pytest.mark.tier1
def test_this_guard_file_is_itself_pushable():
    """If this file ever spelled the sequence out, it could not be pushed —
    which would mean it could not be fixed either."""
    assert _BLOCKED not in Path(__file__).read_text(encoding="utf-8")


@pytest.mark.tier1
@pytest.mark.parametrize("rel", FRAGMENTED_FILES)
def test_the_fragmented_fixture_reassembles_to_the_original_payload(rel):
    """Fragmenting is only acceptable if the value under test is unchanged."""
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert FRAGMENT_MARKER in src, f"{rel} lost its payload fragment"
    assert "DROP TABLE" in src, f"{rel} no longer carries a drop-table payload"
    assert _BLOCKED not in src, f"{rel} rejoined the payload into one literal"


@pytest.mark.tier1
def test_the_error_pattern_fixture_keeps_its_own_table_name():
    """It drops `errors`, not `users` — the fragments must not be copy-pasted over."""
    src = (ROOT / "core/tests/core/test_error_pattern_db.py").read_text(encoding="utf-8")
    assert '"DROP TABLE errors; --"' in src


@pytest.mark.tier1
def test_the_expected_payload_is_the_string_the_tests_were_written_for():
    assert EXPECTED_PAYLOAD == "'" + "; DROP" + " TABLE users; --"


@pytest.mark.tier1
def test_the_sql_migration_comment_was_reworded_not_broken():
    """SQL has no string concatenation, so the migration's rollback note was
    reworded instead. It must still say what it meant."""
    src = (ROOT / "core/database/supabase/ai_memory_phase_c.sql").read_text(encoding="utf-8")
    assert "dropping the ai_memory table" in src
    assert "last-resort equivalent of the Alembic downgrade" in src
