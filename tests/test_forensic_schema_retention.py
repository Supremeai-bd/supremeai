"""Unit tests for scripts/ops/forensic_schema_retention.py (Issue #1193/#1047).

The RPC itself (fn_drop_expired_forensic_schemas) is exercised live against
the Supabase instance before this PR: a throwaway forensics_20260101 schema
(335 days old) was dropped by `SELECT * FROM fn_drop_expired_forensic_schemas(29)`
while the real forensics_20261124 (8 days old) survived a p_days=30 call
untouched. These tests cover the Python wrapper's own logic — TTL resolution
and the HTTP call shape — without touching a live database.
"""

from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ops"))
import forensic_schema_retention as mod  # noqa: E402


class TestGetRetentionDays:
    def test_default_is_30(self, monkeypatch):
        monkeypatch.delenv("FORENSIC_SCHEMA_RETENTION_DAYS", raising=False)
        assert mod.get_retention_days(None) == 30

    def test_explicit_overrides_env(self, monkeypatch):
        monkeypatch.setenv("FORENSIC_SCHEMA_RETENTION_DAYS", "90")
        assert mod.get_retention_days(7) == 7

    def test_env_used_when_no_explicit(self, monkeypatch):
        monkeypatch.setenv("FORENSIC_SCHEMA_RETENTION_DAYS", "14")
        assert mod.get_retention_days(None) == 14

    def test_zero_rejected(self):
        with pytest.raises(ValueError, match=">= 1"):
            mod.get_retention_days(0)

    def test_negative_rejected(self):
        with pytest.raises(ValueError, match=">= 1"):
            mod.get_retention_days(-5)

    def test_garbage_env_rejected_not_silently_defaulted(self, monkeypatch):
        """A typo in the env var must not silently fall back to the default —
        same honesty rule as core/ai_memory/retention.get_retention_days."""
        monkeypatch.setenv("FORENSIC_SCHEMA_RETENTION_DAYS", "not-a-number")
        with pytest.raises(ValueError, match="must be an integer"):
            mod.get_retention_days(None)


class TestRunCleanup:
    def test_calls_the_correct_rpc_endpoint_with_p_days(self):
        fake_resp = MagicMock()
        fake_resp.read.return_value = json.dumps([
            {"dropped_schema": "forensics_20260101", "table_count": 1, "schema_age_days": 335},
        ]).encode("utf-8")
        fake_resp.__enter__ = lambda self: fake_resp
        fake_resp.__exit__ = lambda *a: None
        with patch("urllib.request.urlopen", return_value=fake_resp) as mocked:
            result = mod.run_cleanup(30, url="https://x.supabase.co", key="svc-key")
        assert result == [{"dropped_schema": "forensics_20260101", "table_count": 1, "schema_age_days": 335}]
        sent_req = mocked.call_args[0][0]
        assert sent_req.full_url == "https://x.supabase.co/rest/v1/rpc/fn_drop_expired_forensic_schemas"
        assert json.loads(sent_req.data) == {"p_days": 30}
        assert sent_req.headers["Apikey"] == "svc-key"

    def test_empty_result_is_a_valid_noop(self):
        fake_resp = MagicMock()
        fake_resp.read.return_value = b"[]"
        fake_resp.__enter__ = lambda self: fake_resp
        fake_resp.__exit__ = lambda *a: None
        with patch("urllib.request.urlopen", return_value=fake_resp):
            result = mod.run_cleanup(30, url="https://x.supabase.co", key="svc-key")
        assert result == []

    def test_http_error_raises_not_swallowed(self):
        """A cleanup that could not run must not be reported as 'nothing to clean'."""
        err = urllib.error.HTTPError(
            "https://x.supabase.co/rest/v1/rpc/fn_drop_expired_forensic_schemas",
            500, "Internal Server Error", {}, None,
        )
        err.read = lambda: b'{"message": "db error"}'
        with patch("urllib.request.urlopen", side_effect=err):
            with pytest.raises(RuntimeError, match="HTTP 500"):
                mod.run_cleanup(30, url="https://x.supabase.co", key="svc-key")

    def test_non_list_response_shape_raises(self):
        fake_resp = MagicMock()
        fake_resp.read.return_value = b'{"unexpected": "shape"}'
        fake_resp.__enter__ = lambda self: fake_resp
        fake_resp.__exit__ = lambda *a: None
        with patch("urllib.request.urlopen", return_value=fake_resp):
            with pytest.raises(RuntimeError, match="unexpected RPC response shape"):
                mod.run_cleanup(30, url="https://x.supabase.co", key="svc-key")


class TestMain:
    def test_dry_run_makes_no_network_call(self, monkeypatch, capsys):
        monkeypatch.setattr(sys, "argv", ["forensic_schema_retention.py", "--dry-run"])
        with patch("urllib.request.urlopen") as mocked:
            rc = mod.main()
        assert rc == 0
        mocked.assert_not_called()
        assert "dry-run" in capsys.readouterr().out

    def test_missing_credentials_fails_closed(self, monkeypatch):
        monkeypatch.delenv("SUPABASE_URL", raising=False)
        monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
        monkeypatch.setattr(sys, "argv", ["forensic_schema_retention.py"])
        assert mod.main() == 1

    def test_invalid_ttl_fails_closed_before_any_network_call(self, monkeypatch):
        monkeypatch.setattr(sys, "argv", ["forensic_schema_retention.py", "--ttl-days", "0"])
        with patch("urllib.request.urlopen") as mocked:
            rc = mod.main()
        assert rc == 1
        mocked.assert_not_called()

    def test_reports_dropped_schemas_on_success(self, monkeypatch, capsys):
        monkeypatch.setenv("SUPABASE_URL", "https://x.supabase.co")
        monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "svc-key")
        monkeypatch.setattr(sys, "argv", ["forensic_schema_retention.py"])
        with patch.object(mod, "run_cleanup", return_value=[
            {"dropped_schema": "forensics_20260101", "table_count": 1, "schema_age_days": 335},
        ]):
            rc = mod.main()
        assert rc == 0
        out = capsys.readouterr().out
        assert "forensics_20260101" in out
        assert "dropped 1 expired schema" in out

    def test_reports_nothing_to_drop(self, monkeypatch, capsys):
        monkeypatch.setenv("SUPABASE_URL", "https://x.supabase.co")
        monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "svc-key")
        monkeypatch.setattr(sys, "argv", ["forensic_schema_retention.py"])
        with patch.object(mod, "run_cleanup", return_value=[]):
            rc = mod.main()
        assert rc == 0
        assert "nothing dropped" in capsys.readouterr().out
