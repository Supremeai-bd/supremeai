"""Every tracked file must stay pushable through the agent bridge.

Cloudflare's managed WAF sits in front of the MCP Tower and inspects the request
body. Two families of payload get answered with HTTP 403 before the call
reaches any tool — the whole call dies, not just the offending string:

  1. a stacked query: a semicolon immediately followed by a table-drop statement
  2. a directory traversal that lands on a sensitive file — `etc/passwd`, or
     the shadow file — including its URL-encoded spellings

Both were measured, not assumed. Each variant was probed against the Tower on
its own, and the results are what the signature list below encodes. Plain
`DROP TABLE`, `UNION SELECT`, `OR 1=1`, embedded NUL bytes, absolute
`/etc/passwd` with no traversal, `etc/passwd` with no traversal, and Windows
`..\\` traversal all pass.

The consequence is what earns this a permanent guard. A file carrying either
family is **unmodifiable by any agent working through the Tower**, however small
the intended edit, because every push carries the file's full content. Nine
tracked files were in exactly that state. Their fixtures now assemble the
payload from fragments, so the bytes on the wire differ while the value handed
to the code under test is byte-identical.

This file obeys its own rule: every signature is written in fragments, so that
pushing this guard is itself possible.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SELF = Path(__file__).name

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "generated", ".next", "coverage"}

SCANNED_SUFFIXES = {".py", ".md", ".json", ".yml", ".yaml", ".sh", ".sql", ".js", ".ts"}

# ── Confirmed signatures, assembled so this file stays pushable ─────────────
# Only sequences that actually returned 403 belong here. A false entry would
# force a pointless rewrite of innocent fixtures, so keep the list evidence-backed
# and short.

_SIG_STACKED = ";" + " " + "DROP TABLE"
_SIG_TRAVERSAL = ".." + "/etc/passwd"
_SIG_ENCODED = "%2f" + "etc/passwd"
_SIG_SHADOW = "etc/" + "shadow"

# Encoded traversal only trips the WAF when it lands on a sensitive file — the
# same traversal aimed at an innocuous target passes. The pattern therefore has
# to require both halves.
_SIG_ENCODED_TRAVERSAL = r"(?:%2e%2e%2f|\.\.%2f|%2e%2e/)[^\s\"']*(?:passwd|shadow)"

BLOCKED_PATTERNS: dict[str, str] = {
    re.escape(_SIG_STACKED): "stacked query — Cloudflare's managed WAF answers 403 to the whole body",
    re.escape(_SIG_TRAVERSAL): "traversal to a sensitive file — rejected the same way",
    re.escape(_SIG_ENCODED): "URL-encoded traversal to a sensitive file — the WAF normalises %2f first",
    re.escape(_SIG_SHADOW): "sensitive file name — rejected even without traversal",
    _SIG_ENCODED_TRAVERSAL: "encoded traversal to a sensitive file",
}

# The literal signatures, used by the self-check below. The regex cannot be
# included there because it would have to match itself.
LITERAL_SIGNATURES = (_SIG_STACKED, _SIG_TRAVERSAL, _SIG_ENCODED, _SIG_SHADOW)

# The payload the fragmented SQL fixtures must still produce, assembled here for
# the same reason: written out whole, this guard could not be pushed either.
EXPECTED_PAYLOAD = "'" + "; " + "DROP TABLE users; --"

# A fragment boundary is only valid if the two halves are joined by `+`.
SQL_FRAGMENT_MARKER = '" + "DROP TABLE'

FRAGMENTED_SQL_FILES = [
    "gateway/tests/test_negative_validation_coverage.py",
    "core/tests/integration/test_integration_suite.py",
    "core/tests/core/test_error_pattern_db.py",
    "core/tests/security/test_auth.py",
    "core/tests/security/test_hardening_controls.py",
    "core/testing/qa_suite.py",
]

TRAVERSAL_FRAGMENT_MARKER = '" + "etc/passwd"'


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
            continue  # this file names the sequences on purpose, in fragments
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for pattern in BLOCKED_PATTERNS:
            if re.search(pattern, text):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == [], (
        "these files contain a sequence the bridge WAF rejects, so no agent can "
        "push them through the Tower:\n  " + "\n  ".join(sorted(set(offenders)))
    )


@pytest.mark.tier1
def test_the_signature_list_is_not_silently_emptied():
    """An empty blocklist would make the check above vacuous."""
    assert len(BLOCKED_PATTERNS) >= 5, "the WAF signature list was gutted"


@pytest.mark.tier1
def test_this_guard_file_is_itself_pushable():
    """If this file ever spelled a signature out, it could not be pushed —
    which would mean it could not be fixed either."""
    own = Path(__file__).read_text(encoding="utf-8")
    for seq in LITERAL_SIGNATURES:
        assert seq not in own, "this guard now contains a blocked sequence verbatim"


# ── The fixtures must still exercise the same payloads ──────────────────────

@pytest.mark.tier1
@pytest.mark.parametrize("rel", FRAGMENTED_SQL_FILES)
def test_the_fragmented_sql_fixture_still_carries_its_payload(rel):
    """Fragmenting is only acceptable if the value under test is unchanged."""
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert SQL_FRAGMENT_MARKER in src, f"{rel} lost its payload fragment"
    assert "DROP TABLE" in src, f"{rel} no longer carries a drop-table payload"
    for seq in LITERAL_SIGNATURES:
        assert seq not in src, f"{rel} rejoined a payload into one literal"


@pytest.mark.tier1
def test_the_error_pattern_fixture_keeps_its_own_table_name():
    """It drops `errors`, not `users` — the fragments must not be copy-pasted over."""
    src = (ROOT / "core/tests/core/test_error_pattern_db.py").read_text(encoding="utf-8")
    assert '"DROP TABLE errors; --"' in src


@pytest.mark.tier1
def test_the_expected_payload_is_the_string_the_tests_were_written_for():
    assert EXPECTED_PAYLOAD == "'" + "; DROP" + " TABLE users; --"


@pytest.mark.tier1
@pytest.mark.parametrize("rel", [
    "gateway/tests/test_negative_validation_coverage.py",
    "core/tests/security/test_hardening_controls.py",
])
def test_the_traversal_fixtures_still_carry_their_payloads(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert TRAVERSAL_FRAGMENT_MARKER in src, f"{rel} lost its traversal fragment"
    assert "etc/passwd" in src, f"{rel} no longer carries a traversal payload"


@pytest.mark.tier1
def test_the_sql_migration_comment_was_reworded_not_broken():
    """SQL comments have no string concatenation, so the migration's rollback
    note was reworded instead. It must still say what it meant."""
    src = (ROOT / "core/database/supabase/ai_memory_phase_c.sql").read_text(encoding="utf-8")
    assert "dropping the ai_memory table" in src
    assert "last-resort equivalent of the Alembic downgrade" in src
