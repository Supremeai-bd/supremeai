"""বাংলা (#1492): real checker with offline DB seam; no credentials/queries sent to prod."""
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from scripts.ci import check_database_schema as checker


def connection(user="ci_schema_check_ro", readonly="on"):
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (user, readonly)
    return conn


@pytest.mark.parametrize("user", ["postgres", "supabase_admin", "some_other_readonly_role"])
def test_readonly_session_does_not_authorize_wrong_role(user, capsys):
    conn = connection(user)
    with pytest.raises(SystemExit) as exc:
        checker.verify_readonly_identity(conn)
    assert exc.value.code == 2
    assert "ERROR" in capsys.readouterr().err


def test_dedicated_identity_still_requires_readonly_session():
    with pytest.raises(SystemExit) as exc:
        checker.verify_readonly_identity(connection(readonly="off"))
    assert exc.value.code == 2


def test_dedicated_readonly_identity_is_accepted():
    conn = connection()
    assert checker.verify_readonly_identity(conn) is None
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.execute.assert_called_once_with("SELECT current_user, current_setting('transaction_read_only')")


@pytest.mark.parametrize("ipv6,exit_code", [(False, 2), (True, 3)])
def test_connection_failure_never_copies_exception_body_and_reports_unknown(tmp_path, monkeypatch, capsys, ipv6, exit_code):
    body = "Network is unreachable: SECRET_FIXTURE" if ipv6 else "authentication failed: SECRET_FIXTURE"
    connect = Mock(side_effect=RuntimeError(body))
    monkeypatch.setattr(checker, "psycopg2", SimpleNamespace(connect=connect))
    monkeypatch.setattr(checker, "load_contract", lambda: {})
    monkeypatch.setattr(checker, "get_db_url", lambda: "supabase-fixture")
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert checker.main() == exit_code
    logs = capsys.readouterr()
    assert "SECRET_FIXTURE" not in logs.out + logs.err
    assert summary.exists()
    text = summary.read_text()
    assert "UNKNOWN" in text and "NOT" in text
    assert "SECRET_FIXTURE" not in text


def test_wrong_identity_never_reaches_catalogue_queries_and_connection_closes(monkeypatch):
    conn = connection("postgres")
    monkeypatch.setattr(checker, "psycopg2", SimpleNamespace(connect=Mock(return_value=conn)))
    monkeypatch.setattr(checker, "load_contract", lambda: {})
    monkeypatch.setattr(checker, "get_db_url", lambda: "fixture-dsn")
    fetch = Mock(side_effect=AssertionError("Unexpected catalogue scan"))
    monkeypatch.setattr(checker, "fetch_live_schema", fetch)
    with pytest.raises(SystemExit) as exc:
        checker.main()
    assert exc.value.code == 2
    conn.set_session.assert_called_once_with(readonly=True, autocommit=True)
    fetch.assert_not_called()
    conn.close.assert_called_once()


def test_dedicated_readonly_main_retains_real_schema_diff_exit_codes(monkeypatch):
    monkeypatch.setattr(checker, "load_contract", lambda: {"tables": {"required_fixture": {}}})
    monkeypatch.setattr(checker, "get_db_url", lambda: "fixture-dsn")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    for tables, expected in [(set(), 1), ({"required_fixture"}, 0)]:
        conn = connection()
        monkeypatch.setattr(checker, "psycopg2", SimpleNamespace(connect=Mock(return_value=conn)))
        monkeypatch.setattr(checker, "fetch_live_schema", lambda _, _tables=tables: (_tables, {}, set(), set()))  # বাংলা মন্তব্য: B023 — default-arg binding, একই iteration-এ ডাকা হয়
        assert checker.main() == expected
        conn.close.assert_called_once()


def test_failed_readonly_session_setup_closes_connection_and_is_unknown(tmp_path, monkeypatch, capsys):
    conn = connection()
    conn.set_session.side_effect = RuntimeError("SECRET_FIXTURE")
    monkeypatch.setattr(checker, "psycopg2", SimpleNamespace(connect=Mock(return_value=conn)))
    monkeypatch.setattr(checker, "load_contract", lambda: {})
    monkeypatch.setattr(checker, "get_db_url", lambda: "fixture-dsn")
    dest = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(dest))
    assert checker.main() == 2
    conn.close.assert_called_once()
    logs = capsys.readouterr()
    assert "SECRET_FIXTURE" not in logs.out + logs.err + dest.read_text()
    assert "UNKNOWN" in dest.read_text()
