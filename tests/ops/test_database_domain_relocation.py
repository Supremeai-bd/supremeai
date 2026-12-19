"""Database layout aliases preserve live module state and trust semantics."""
import importlib
import ssl
from types import SimpleNamespace


def test_schema_gate_alias_shares_monkeypatch_and_cache(monkeypatch):
    old = importlib.import_module('core.db_schema_gate')
    new = importlib.import_module('core.database.db_schema_gate')
    assert old is new
    monkeypatch.setattr(old, '_cache', {'checked_at': 0.0, 'status': None})
    monkeypatch.setattr(old, '_rest_base_and_key', lambda: ('https://example.invalid', 'secret'))
    monkeypatch.setattr(old, '_probe_table', lambda base, key, table: 'missing' if table == 'ai_memory' else 'present')
    result = new.check_schema_status(force=True)
    assert result['missing'] == ['ai_memory']
    assert new.production_schema_incompatible() == 'missing required table(s): ai_memory'
    assert 'secret' not in str(result)


def test_ssl_alias_and_verify_full(monkeypatch):
    old = importlib.import_module('core.db_ssl')
    new = importlib.import_module('core.database.ssl_context')
    assert old is new
    monkeypatch.setattr(old, 'settings', SimpleNamespace(supabase_db_ca_cert=None))
    context = new.build_supabase_ssl_context()
    assert context.check_hostname is True
    assert context.verify_mode == ssl.CERT_REQUIRED


def test_unknown_schema_is_not_fabricated_as_missing(monkeypatch):
    gate = importlib.import_module('core.database.db_schema_gate')
    monkeypatch.setattr(gate, '_cache', {'checked_at': 0.0, 'status': None})
    monkeypatch.setattr(gate, '_rest_base_and_key', lambda: None)
    status = gate.check_schema_status(force=True)
    assert status['checked'] is False
    assert status['missing'] == []
    assert gate.production_schema_incompatible() is None


def test_invalid_custom_ca_does_not_disable_verification(monkeypatch):
    mod = importlib.import_module('core.database.ssl_context')
    monkeypatch.setattr(mod, 'settings', SimpleNamespace(supabase_db_ca_cert='not a CA certificate'))
    context = mod.build_supabase_ssl_context()
    assert context.check_hostname is True
    assert context.verify_mode == ssl.CERT_REQUIRED


def test_schema_scanner_tracks_canonical_finding():
    """Relocation must not silently unbaseline or exclude the schema probe."""
    import json
    from pathlib import Path
    from scripts.ci.bandit_sast_guard import in_scan_targets

    root = Path(__file__).resolve().parents[2]
    old = 'core/db_schema_gate.py'
    new = 'core/database/db_schema_gate.py'
    baseline = json.loads((root / 'scripts/ci/bandit_sast_baseline.json').read_text())
    assert in_scan_targets(old) and in_scan_targets(new)
    assert old not in baseline['findings']
    assert baseline['findings'][new] == {'B310': 1}


def test_schema_contract_rejects_invalid_canonical_even_with_legacy_decoy(tmp_path, monkeypatch, capsys):
    """Do not let legacy shim contents masquerade as canonical table registry."""
    import sys
    from scripts.ci import schema_contract

    core = tmp_path / 'core'
    (core / 'database').mkdir(parents=True)
    (core / 'database/db_schema_gate.py').write_text('# broken or incomplete registry\n')
    (core / 'db_schema_gate.py').write_text(
        'REQUIRED_TABLES: tuple[str, ...] = ("automation_executions", "ai_memory", "task_checkpoints")\n'
    )
    monkeypatch.setattr(schema_contract, 'REPO_ROOT', tmp_path)
    monkeypatch.setattr(sys, 'argv', ['schema_contract.py', '--check'])
    assert schema_contract.main() == 1
    assert 'could not parse REQUIRED_TABLES' in capsys.readouterr().out
