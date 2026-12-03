"""বাংলা মন্তব্য: canonical source writer কেবল trusted private production lane-এ; PR বা payload code নয়।"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def job():
    return yaml.safe_load((ROOT / '.github/workflows/unified-pipeline.yml').read_text())['jobs']['sync-ui-source']


def test_uses_existing_pipeline_and_upstream_verification():
    config = job()
    assert {'resolve-execution-tier', 'fatal-gate', 'syntax-and-governance-gate', 'edge-gateway-gate'} <= set(config['needs'])
    assert config['environment'] == 'production'
    assert config['permissions'] == {'contents': 'read'}


def test_main_only_and_explicit_trusted_events_not_pr():
    condition = job()['if']
    assert "github.ref == 'refs/heads/main'" in condition
    assert "github.event_name == 'push'" in condition
    assert "github.event_name == 'repository_dispatch'" in condition
    assert "github.event.action == 'public-main-push'" in condition
    assert 'inputs.rollback_service == \'none\'' in condition
    assert "github.event_name == 'pull_request'" not in condition
    assert 'client_payload' not in condition


def test_serial_job_does_not_cancel_a_write_in_progress():
    assert job()['concurrency'] == {'group': 'canonical-ui-source-production', 'cancel-in-progress': False}


def test_checkout_does_not_persist_credentials_and_mutation_is_explicit():
    steps = job()['steps']
    assert steps[0]['with']['persist-credentials'] is False
    sync = next(step for step in steps if step.get('name') == 'Sync and verify canonical English dictionary')
    assert sync['run'].endswith('node infrastructure/edge-gateway/scripts/sync-ui-source.mjs --write')
    assert 'scripts/runtime/infisical_bootstrap.py' in sync['run']
    assert 'continue-on-error' not in sync
    assert 'client_payload' not in sync['run']
    assert sync['env']['SUPABASE_SERVICE_ROLE_KEY'] == '${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}'
    assert sync['env']['GH_TOKEN'] == '${{ github.token }}'
