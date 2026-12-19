#!/usr/bin/env python3
"""tests/test_landing_block_reason.py — contract tests for scripts/ci/landing_block_reason.py.

The landing-guard helper parses a `tiny_brain_pr_guard.py --recheck-candidate`
log and extracts the block reason from the LAST valid single-line JSON object
that carries a `decision` key. Flagged missing-coverage by the test parity
guard's fail-closed sweep (#2265 nightly reds) — this file closes that debt.

Pins the pure contracts hermetically (no network, no repo mutations):
  - block_reason(): last-decision-JSON-wins; non-JSON and malformed lines are
    ignored; JSON dicts without a `decision` key are ignored; null/missing
    reason degrades to ""; empty input -> "";
  - main(): wrong arity exits 2 with usage on stderr; a readable log prints
    the extracted reason verbatim; an unreadable path prints an empty line
    and still exits 0 (caller stays red — fail-closed, honest degradation).

Fully offline, stdlib-only, dual mode (unittest + pytest).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts" / "ci"))

import landing_block_reason as lbr


def _line(obj: dict) -> str:
    return json.dumps(obj)


class TestBlockReason(unittest.TestCase):
    def test_empty_input_yields_empty_reason(self):
        self.assertEqual(lbr.block_reason([]), "")

    def test_last_valid_decision_json_wins(self):
        lines = [
            _line({"decision": "block", "reason": "first"}),
            _line({"decision": "block", "reason": "second"}),
        ]
        self.assertEqual(lbr.block_reason(lines), "second")

    def test_plain_text_lines_are_ignored(self):
        lines = [
            "notice: some gh output",
            "  * another free-form line mentioning block reason words",
            _line({"decision": "block", "reason": "the-real-reason"}),
        ]
        self.assertEqual(lbr.block_reason(lines), "the-real-reason")

    def test_malformed_json_lines_are_skipped(self):
        lines = [
            '{"decision": "block", "reason": "truncated',  # invalid JSON
            _line({"decision": "block", "reason": "valid"}),
        ]
        self.assertEqual(lbr.block_reason(lines), "valid")

    def test_json_without_decision_key_is_ignored(self):
        lines = [
            _line({"unrelated": "payload"}),
            _line({"decision": "block", "reason": "decided"}),
        ]
        self.assertEqual(lbr.block_reason(lines), "decided")

    def test_null_reason_degrades_to_empty_string(self):
        self.assertEqual(lbr.block_reason([_line({"decision": "block", "reason": None})]), "")
        self.assertEqual(lbr.block_reason([_line({"decision": "block"})]), "")

    def test_non_dict_json_is_ignored(self):
        self.assertEqual(lbr.block_reason(['["a", "list"]', '"bare string"']), "")

    def test_reason_is_stringified(self):
        self.assertEqual(lbr.block_reason([_line({"decision": "block", "reason": 403})]), "403")


class TestMain(unittest.TestCase):
    def _run_main(self, argv: list[str]):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = lbr.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_wrong_arity_exits_2_with_usage(self):
        rc, out, err = self._run_main([])
        self.assertEqual(rc, 2)
        self.assertIn("usage", err)
        rc, _out, err = self._run_main(["a", "b"])
        self.assertEqual(rc, 2)
        self.assertIn("usage", err)

    def test_readable_log_prints_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "recheck.log"
            path.write_text(
                "preflight notice\n" + _line({"decision": "block", "reason": "owner-approval-gate"}) + "\n",
                encoding="utf-8",
            )
            rc, out, _err = self._run_main([str(path)])
            self.assertEqual(rc, 0)
            self.assertEqual(out.strip(), "owner-approval-gate")

    def test_unreadable_path_prints_empty_and_exits_0(self):
        missing = Path(tempfile.gettempdir()) / "no-such-recheck-log-2265.log"
        self.assertFalse(missing.exists())
        rc, out, _err = self._run_main([str(missing)])
        self.assertEqual(rc, 0)
        self.assertEqual(out, "\n")

    def test_mismatched_extension_content_still_parses(self):
        # বাংলা: caller যেকোনো log পাঠাতে পারে — extension-নিরপেক্ষ থাকা চুক্তি।
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "recheck.txt"
            path.write_text(_line({"decision": "block", "reason": "ci-red"}), encoding="utf-8")
            rc, out, _err = self._run_main([str(path)])
            self.assertEqual(rc, 0)
            self.assertEqual(out.strip(), "ci-red")
            self.assertTrue(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
