"""Shrink Batch 2c: consolidated small tests/ci guard tests (20 files -> 1).

Mechanical AST merge of the <50-line tests/ci/test_*.py files listed in the
section headers below. Test function names preserved (50 tests); module-level
helpers/constants namespaced per source file. Excluded, kept separate:
test_queue_ops_rank1_update.py (zero-test import-time file) and
test_shrink_closure_check.py (closure harness smoke tests).
"""

from __future__ import annotations

import sys
from pathlib import Path


mcp_policy_dynamic_bridge__APPS_DIR = str(Path(__file__).resolve().parents[2] / 'apps')

if mcp_policy_dynamic_bridge__APPS_DIR not in sys.path:
    sys.path.insert(0, mcp_policy_dynamic_bridge__APPS_DIR)

from pathlib import Path

from ops.ci.ci_basic_autofix import ALLOWLIST, _is_protected, run_action

import json

from ops.ci.ci_metrics_report import compute_pr_metrics

from ops.ci import active_slot_status, prune_actions_caches, strip_damage_guard

import importlib.util

import subprocess

import sys

import re

import apps.core.security.infisical_loader as infisical_loader

import ops.ci.generate_env_example as gen_env

import yaml

from core.mcp_runtime.mcp_policy import evaluate_tool, evaluate_tool_with_dynamic_policy

import os

import shutil

import pytest

from pathlib import Path, PurePosixPath

from ops.ci.root_layout_guard import CANONICAL_ROOT_DIRS, LEGACY_ROOT_DIRS, find_disallowed_root_dirs

from nightly_ops_support import nightly_text

from ops.ci import tiny_brain_pr_guard as guard

from types import SimpleNamespace

from ops.ops import wiring_atlas


# --- tests/ci/test_binding_rls_migration.py ---

binding_rls_migration__ROOT = Path(__file__).resolve().parents[2]

binding_rls_migration__MIGRATION = binding_rls_migration__ROOT / 'infra/supabase/migrations/20261224103000_harden_model_binding_access.sql'

def test_binding_migration_is_guarded_idempotent_and_server_only():
    sql = binding_rls_migration__MIGRATION.read_text(encoding='utf-8')
    assert "to_regclass('public.binding_audit')" in sql
    assert "to_regclass('public.model_bindings')" in sql
    assert 'IF binding_table IS NOT NULL THEN' in sql
    assert 'ALTER TABLE %s ENABLE ROW LEVEL SECURITY' in sql
    assert 'ALTER TABLE %s FORCE ROW LEVEL SECURITY' in sql
    assert 'REVOKE ALL PRIVILEGES ON TABLE %s FROM PUBLIC, anon, authenticated' in sql
    assert 'REVOKE' in sql and 'FROM service_role' not in sql
    assert 'BEGIN;' in sql and 'COMMIT;' in sql

def test_gateway_binding_routes_remain_superadmin_gated():
    source = (binding_rls_migration__ROOT / 'apps/gateway/service/model_binding_routes.py').read_text(encoding='utf-8')
    assert 'def _require_superadmin' in source
    assert source.count('_require_superadmin(x_superadmin_key)') >= 3


# --- tests/ci/test_browser_dockerfile_layout.py ---

browser_dockerfile_layout__ROOT = Path(__file__).resolve().parents[2]

def test_browser_dockerfile_requirements_and_bs4() -> None:
    dockerfile = (browser_dockerfile_layout__ROOT / 'apps' / 'browser' / 'Dockerfile').read_text(encoding='utf-8')
    reqs = (browser_dockerfile_layout__ROOT / 'apps' / 'browser' / 'requirements.txt').read_text(encoding='utf-8')
    assert 'COPY requirements.txt ./' in dockerfile
    assert 'beautifulsoup4==' in reqs, 'apps/browser/requirements.txt must pin beautifulsoup4 for web_scraper.py'


# --- tests/ci/test_ci_basic_autofix.py ---

def test_protected_paths():
    assert _is_protected('.github/workflows/unified-pipeline.yml')
    assert _is_protected('render.yaml')
    assert not _is_protected('docs/architecture/MODULE_MAP.md')

def test_unknown_action_fails_closed(tmp_path: Path):
    r = run_action('rm_rf', root=tmp_path, apply=True)
    assert r.applied is False
    assert r.reason == 'not_allowlisted'

def test_dry_run_does_not_apply(tmp_path: Path):
    r = run_action('module_layout_guard', root=tmp_path, apply=False)
    assert r.applied is False
    assert r.reason == 'dry_run'

def test_allowlist_has_core_generators_and_no_protected_paths():
    expected = {'generate_env_example', 'generate_agents_md', 'generate_label_policy', 'generate_mcp_policy', 'openapi_spec_parity', 'hoppscotch_parity', 'sync_deployment_config', 'secret_graph_regen'}
    assert expected.issubset(ALLOWLIST.keys())
    for name, spec in ALLOWLIST.items():
        assert 'check_cmd' in spec, f'{name} missing check_cmd'
        for path in spec['allowed_paths']:
            assert not _is_protected(path), f'{name} allowed_path {path} is protected'

def test_allowlist_scripts_exist_on_disk():
    repo_root = Path(__file__).resolve().parents[2]
    for name, spec in ALLOWLIST.items():
        for key in ('check_cmd', 'cmd'):
            argv = spec[key]
            assert len(argv) >= 2, f'{name}.{key} missing script path'
            script = repo_root / argv[1]
            assert script.is_file(), f'{name}.{key} script not found: {argv[1]}'


# --- tests/ci/test_ci_metrics_report.py ---

def test_ttfg_and_reruns():
    m = compute_pr_metrics(pr_number=10, pr_created_at='2026-12-13T00:00:00Z', merged_at='2026-12-13T01:00:00Z', runs=[{'status': 'completed', 'conclusion': 'failure', 'created_at': '2026-12-13T00:05:00Z', 'updated_at': '2026-12-13T00:10:00Z'}, {'status': 'completed', 'conclusion': 'success', 'created_at': '2026-12-13T00:20:00Z', 'updated_at': '2026-12-13T00:30:00Z', 'actions_minutes': 12.5}, {'status': 'completed', 'conclusion': 'success', 'created_at': '2026-12-13T00:40:00Z', 'updated_at': '2026-12-13T00:45:00Z', 'held_not_verified': True, 'actions_minutes': 0.2}])
    assert m.run_count == 3
    assert m.reruns_per_merge == 2
    assert m.first_green_at == '2026-12-13T00:30:00Z'
    assert m.time_to_first_green_seconds == 1800
    assert m.false_green_held_runs == 1
    assert m.actions_minutes == 12.7

def test_no_green():
    m = compute_pr_metrics(pr_number=1, pr_created_at='2026-12-13T00:00:00Z', merged_at=None, runs=[])
    d = m.as_dict()
    assert d['first_green_at'] is None
    assert d['time_to_first_green_seconds'] is None
    assert d['reruns_per_merge'] == 0


# --- tests/ci/test_ci_script_parity.py ---

def test_active_slot_status_dry_run_renders_table():
    md = active_slot_status.build_summary_markdown(dry_run=True)
    assert 'Active Backend Slot Status' in md
    assert 'Tiny AI Brain' in md

def test_prune_actions_caches_imports_and_exposes_main():
    assert callable(prune_actions_caches.main)

def test_strip_damage_guard_imports_and_exposes_main():
    assert callable(strip_damage_guard.main)


# --- tests/ci/test_dev_verify.py ---

dev_verify__ROOT = Path(__file__).resolve().parents[2]

def dev_verify___run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(dev_verify__ROOT / 'ops/ci/dev_verify.py'), *args], cwd=str(dev_verify__ROOT), capture_output=True, text=True, timeout=600)

def test_dev_verify_skip_labs_json_contract():
    proc = dev_verify___run('--skip-labs', '--json')
    data = json.loads(proc.stdout)
    assert proc.returncode == 0
    names = [c['name'] for c in data['checks']]
    assert names == ['agent_catalog', 'detector_measurement', 'connections_board', 'verification_labs']
    by_name = {c['name']: c for c in data['checks']}
    assert by_name['agent_catalog']['status'] == 'pass'
    assert by_name['detector_measurement']['status'] == 'pass'
    assert '15/15' in by_name['detector_measurement']['detail']
    assert by_name['verification_labs']['status'] == 'skip'
    assert data['summary']['fail'] == 0 and data['summary']['total'] == 4

def test_dev_verify_text_mode():
    proc = dev_verify___run('--skip-labs')
    assert proc.returncode == 0
    assert '[pass] agent_catalog' in proc.stdout
    assert proc.stdout.rstrip().endswith('skip=1')

def test_check_labs_skip_row_pure():
    spec = importlib.util.spec_from_file_location('dev_verify_under_test', dev_verify__ROOT / 'ops/ci/dev_verify.py')
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    row = mod.check_labs(skip=True, timeout=10)
    assert row == {'name': 'verification_labs', 'status': 'skip', 'detail': '--skip-labs'}


# --- tests/ci/test_feature_catalog_links.py ---

feature_catalog_links__ROOT = Path(__file__).resolve().parents[2]

feature_catalog_links__DOCUMENTS = (feature_catalog_links__ROOT / 'docs/features/README.md', feature_catalog_links__ROOT / 'docs/architecture/MONOREPO_TRANSITION_2297.md')

feature_catalog_links__LINK = re.compile('\\]\\(([^)#]+)(?:#[^)]*)?\\)')

def test_catalog_relative_links_resolve_inside_repository():
    missing = []
    for document in feature_catalog_links__DOCUMENTS:
        for target in feature_catalog_links__LINK.findall(document.read_text(encoding='utf-8')):
            if '://' in target or target.startswith('mailto:'):
                continue
            path = (document.parent / target).resolve()
            if not path.is_relative_to(feature_catalog_links__ROOT) or not path.exists():
                missing.append(f'{document.relative_to(feature_catalog_links__ROOT)}: {target}')
    assert not missing, 'Missing or out-of-repository links:\n' + '\n'.join(missing)


# --- tests/ci/test_generate_env_example_sync.py ---

def test_sync_infisical_key_names_adds_placeholders_never_values(monkeypatch):
    monkeypatch.setattr(infisical_loader, 'fetch_raw_infisical_secrets', lambda environment=None: {'NEW_TEST_VAULT_KEY': 'super-secret-value-do-not-leak', 'routeme_api_key': 'lower-val', 'ROUTEME_API_KEY': 'upper-val'})
    base = 'ROUTEME_API_KEY=\n'
    updated = gen_env.sync_infisical_key_names(base)
    assert 'NEW_TEST_VAULT_KEY=' in updated
    assert 'super-secret-value-do-not-leak' not in updated
    assert 'lower-val' not in updated
    assert 'upper-val' not in updated
    assert 'routeme_api_key=' not in updated


# --- tests/ci/test_local_runner_cloud_rerun_1506.py ---

local_runner_cloud_rerun_1506__ROOT = Path(__file__).resolve().parents[2]

local_runner_cloud_rerun_1506__WF = yaml.safe_load((local_runner_cloud_rerun_1506__ROOT / '.github/workflows/unified-pipeline.yml').read_text(encoding='utf-8'))

local_runner_cloud_rerun_1506__JOBS = local_runner_cloud_rerun_1506__WF['jobs']

local_runner_cloud_rerun_1506__ON = local_runner_cloud_rerun_1506__WF.get(True) or local_runner_cloud_rerun_1506__WF['on']

def test_force_cloud_input_disables_local_tier():
    assert local_runner_cloud_rerun_1506__ON['workflow_dispatch']['inputs']['force_cloud']['type'] == 'boolean'
    assert local_runner_cloud_rerun_1506__ON['workflow_dispatch']['inputs']['force_cloud']['default'] is False
    step = next((s for s in local_runner_cloud_rerun_1506__JOBS['resolve-execution-tier']['steps'] if s.get('id') == 'runner-check'))
    assert '!inputs.force_cloud' in step['env']['ALLOW_LOCAL_CI']

def test_cloud_rerun_only_after_local_failure_and_never_loops():
    assert 'local-failure-cloud-rerun' not in local_runner_cloud_rerun_1506__JOBS

def test_local_job_surfaces_failing_tests():
    assert 'render-heavy-gate' not in local_runner_cloud_rerun_1506__JOBS

def test_pull_requests_still_never_use_the_personal_runner():
    ci_pr = yaml.safe_load((local_runner_cloud_rerun_1506__ROOT / '.github/workflows/ci-pr.yml').read_text(encoding='utf-8'))
    for job in ci_pr['jobs'].values():
        assert 'self-hosted' not in str(job.get('runs-on', ''))


# --- tests/ci/test_main_push_trim.py ---

main_push_trim__ROOT = Path(__file__).resolve().parents[2]

main_push_trim__WF = main_push_trim__ROOT / '.github' / 'workflows'

def main_push_trim___jobs(name: str) -> dict:
    return yaml.safe_load((main_push_trim__WF / name).read_text(encoding='utf-8'))['jobs']

def main_push_trim___cond(job: dict) -> str:
    return ' '.join(str(job.get('if', '')).split())

def test_liveness_report_and_log_cleanup_are_nightly_not_per_push() -> None:
    jobs = main_push_trim___jobs('_ci-ops-sync.yml')
    for name in ('service-health', 'cleanup-pipeline-logs'):
        cond = main_push_trim___cond(jobs[name])
        assert "'push'" not in cond, f'{name} আবার প্রতি main push-এ'
        assert "github.event_name == 'schedule'" in cond, f'{name}: nightly পথ হারিয়েছে'
        assert 'workflow_dispatch' in cond, f'{name}: manual পথ হারিয়েছে'

def test_collective_knowledge_validation_is_dispatch_only() -> None:
    cond = main_push_trim___cond(main_push_trim___jobs('_ci-mirror-sync.yml')['sync-collective-ai-knowledge'])
    assert "'push'" not in cond
    assert cond.startswith("github.event_name == 'workflow_dispatch'")
    assert "inputs.ai_knowledge_json != ''" in cond and "inputs.ai_knowledge_issue != ''" in cond


# --- tests/ci/test_mcp_policy_dynamic_bridge.py ---

def test_dynamic_deny_overrides_static_allow():
    base_decision, base_risk = evaluate_tool('system_health')
    assert base_decision != 'DENY'
    grants = [('role', 'agent', 'system_health', 'deny', 100)]
    dec, risk = evaluate_tool_with_dynamic_policy('system_health', role='agent', grants=grants)
    assert dec == 'DENY'
    assert risk == base_risk

def test_client_scope_beats_role_scope():
    grants = [('role', 'agent', 'system_health', 'allow', 100), ('client', 'gemini-1', 'system_health', 'deny', 50)]
    dec, _ = evaluate_tool_with_dynamic_policy('system_health', role='agent', client_id='gemini-1', grants=grants)
    assert dec == 'DENY'

def test_empty_grants_denies_without_client_entry():
    # #3125 single rule: explicit grants (even empty) are authoritative --
    # no matching client/role/profile row for a non-admin role -> DENY
    # (pre-#3125 behavior fell back to the static decision).
    expected_risk = evaluate_tool('system_health')[1]
    dec, risk = evaluate_tool_with_dynamic_policy('system_health', role='agent', client_id='gemini-1', grants=[])
    assert dec == 'DENY'
    assert risk == expected_risk


# --- tests/ci/test_nightly_labs_advisory.py ---

nightly_labs_advisory__ROOT = Path(__file__).resolve().parents[2]

nightly_labs_advisory__WORKFLOW = nightly_labs_advisory__ROOT / '.github/workflows/_nightly-monitors.yml'

def nightly_labs_advisory___steps():
    doc = yaml.safe_load(nightly_labs_advisory__WORKFLOW.read_text(encoding='utf-8'))
    return doc['jobs']['secret-hygiene-guards']['steps']

def test_nightly_labs_steps_present_after_surface_drift():
    steps = nightly_labs_advisory___steps()
    names = [s.get('name') for s in steps]
    assert 'Verification labs (advisory)' in names
    assert 'Detector measurement (advisory)' in names
    assert names.index('Repo surface drift (advisory)') < names.index('Verification labs (advisory)')
    assert names.index('Verification labs (advisory)') < names.index('Detector measurement (advisory)')

def test_labs_steps_are_advisory_and_run_the_right_scripts():
    by_name = {s.get('name'): s for s in nightly_labs_advisory___steps()}
    labs_run = by_name['Verification labs (advisory)']['run']
    measure_run = by_name['Detector measurement (advisory)']['run']
    assert 'ops/ci/verification_labs.py --format md' in labs_run
    assert 'ops/ci/measure_detectors.py --format md' in measure_run
    assert '|| true' in labs_run and '|| true' in measure_run
    assert 'GITHUB_STEP_SUMMARY' in labs_run and 'GITHUB_STEP_SUMMARY' in measure_run


# --- tests/ci/test_no_live_github_tokens.py ---

def test_no_github_token_reaches_tests():
    for name in ('GH_TOKEN', 'GITHUB_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GITHUB_ENTERPRISE_TOKEN'):
        assert not os.environ.get(name), name

@pytest.mark.skipif(shutil.which('gh') is None, reason='gh CLI নেই')
def test_gh_cli_is_unauthenticated_inside_tests():
    probe = subprocess.run(['gh', 'auth', 'token'], capture_output=True, text=True, timeout=20, check=False)
    assert probe.returncode != 0 and (not probe.stdout.strip())


# --- tests/ci/test_provider_pool_exclusion_1506.py ---

provider_pool_exclusion_1506__ROOT = Path(__file__).resolve().parents[2]

provider_pool_exclusion_1506__AR_PATH = provider_pool_exclusion_1506__ROOT / 'apps' / 'gateway' / 'service' / 'adaptive_routing.py'

def provider_pool_exclusion_1506___load_adaptive_routing():
    spec = importlib.util.spec_from_file_location('adaptive_routing_1506', provider_pool_exclusion_1506__AR_PATH)
    m = importlib.util.module_from_spec(spec)
    sys.modules.setdefault('adaptive_routing_1506', m)
    spec.loader.exec_module(m)
    return m

def test_deployment_monitor_key_excluded_from_pool():
    """GROQ_API_KEY_DEPLOYMENT_MONITOR পুলে যায় না — ডেডিকেটেড মনিটর-কি সংরক্ষিত।"""
    ar = provider_pool_exclusion_1506___load_adaptive_routing()
    assert ar.is_shared_pool_key_env('GROQ_API_KEY_DEPLOYMENT_MONITOR') is False

def test_regular_suffix_key_still_in_pool():
    """সাধারণ সাফিক্স কি (GROQ_API_KEY_2) আজও পুলে — এক্সক্লুশন অতি-আগ্রাসী নয়।"""
    ar = provider_pool_exclusion_1506___load_adaptive_routing()
    assert ar.is_shared_pool_key_env('GROQ_API_KEY_2') is True

def test_both_scan_sites_use_the_pool_filter():
    """সোর্স-কনট্র্যাক্ট: দুই স্ক্যান-সাইটই adaptive_routing এর ফিল্টার ইমপোর্ট/ব্যবহার করে।"""
    chain_src = (provider_pool_exclusion_1506__ROOT / 'apps' / 'gateway' / 'provider_chain.py').read_text(encoding='utf-8')
    pool_src = (provider_pool_exclusion_1506__ROOT / 'apps' / 'gateway' / 'service' / 'pool.py').read_text(encoding='utf-8')
    assert 'is_shared_pool_key_env' in chain_src, 'provider_chain.py স্ক্যানে পুল-ফিল্টার হারিয়ে গেছে'
    assert 'is_shared_pool_key_env' in pool_src, 'pool.py স্ক্যানে পুল-ফিল্টার হারিয়ে গেছে'
    ar_src = provider_pool_exclusion_1506__AR_PATH.read_text(encoding='utf-8')
    assert '"_MONITOR"' in ar_src or "'_MONITOR'" in ar_src, 'DEDICATED_KEY_ENV_SUFFIXES থেকে _MONITOR সরে গেলে মনিটর-কি পুলে ঢুকে যাবে'


# --- tests/ci/test_reorg_ownership_manifest.py ---

reorg_ownership_manifest__ROOT = Path(__file__).resolve().parents[2]

reorg_ownership_manifest__MANIFEST = reorg_ownership_manifest__ROOT / 'config/ci/reorg_2297_ownership_manifest.json'

def reorg_ownership_manifest__load_manifest():
    return json.loads(reorg_ownership_manifest__MANIFEST.read_text(encoding='utf-8'))

def test_manifest_is_pinned_and_explicitly_not_an_approval():
    data = reorg_ownership_manifest__load_manifest()
    assert data['issue'] == 2297
    assert len(data['base_sha']) == 40
    assert len(data['public_reference_sha']) == 40
    assert data['status'] == 'proposal_only_no_ownership_or_surface_approval'
    assert data['sync_work'] == 'excluded'

def test_source_surfaces_and_local_evidence_exist():
    rows = reorg_ownership_manifest__load_manifest()['surfaces']
    assert len({row['id'] for row in rows}) == len(rows)
    for row in rows:
        for path in [row['current'], *row['evidence']]:
            normalized = PurePosixPath(path)
            assert not normalized.is_absolute() and '..' not in normalized.parts, (row['id'], path)
            assert (reorg_ownership_manifest__ROOT / normalized).exists(), (row['id'], path)
        assert row['responsibility'] and row['notes']
        assert row['disposition'] in {'not_approved', 'retain_review', 'required_root', 'deferred'}

def test_required_roots_and_mirror_are_not_silently_moved():
    rows = {row['id']: row for row in reorg_ownership_manifest__load_manifest()['surfaces']}
    assert rows['github']['proposed'] == '.github/'
    assert rows['github']['disposition'] == 'required_root'
    assert rows['public-mirror']['proposed'] == 'public-mirror/'
    assert rows['public-mirror']['disposition'] == 'deferred'
    for name in ('core', 'gateway', 'browser', 'tower', 'contracts', 'ci', 'ops', 'knowledge'):
        assert rows[name]['disposition'] == 'not_approved'


# --- tests/ci/test_root_layout_guard.py ---

def test_canonical_root_dirs_count_is_nine():
    assert len(CANONICAL_ROOT_DIRS) == 9
    assert 'apps' in CANONICAL_ROOT_DIRS
    assert 'public-mirror' in CANONICAL_ROOT_DIRS
    assert 'skills' in CANONICAL_ROOT_DIRS

def test_disallowed_root_dir_detected(monkeypatch):
    monkeypatch.setattr('ops.ci.root_layout_guard.tracked_top_level_dirs', lambda _root: set(CANONICAL_ROOT_DIRS) | {'random_sprawl'})
    assert find_disallowed_root_dirs(Path('.')) == ['random_sprawl']

def test_frozen_legacy_roots_are_exempt_but_new_sprawl_still_fails(monkeypatch):
    """#2567-এর পরও infrastructure/ + vscode/ ইচ্ছাকৃতভাবে tracked থেকে যায়
    (twin-policy SSOT + legacy npm lock #2059) — ওরা allowlist-এর
    বাইরে, কিন্তু নতুন যেকোনো root dir এখনো fail-close হবে।
    A5 (#2371) দুটো root খালি করেছে (LEGACY_ROOT_DIRS = ∅) — র্যাচেট
    মেকানিজম অক্ষত, shrink-to-empty সম্পন্ন।"""
    monkeypatch.setattr('ops.ci.root_layout_guard.tracked_top_level_dirs', lambda _root: set(CANONICAL_ROOT_DIRS) | set(LEGACY_ROOT_DIRS))
    assert find_disallowed_root_dirs(Path('.')) == []
    monkeypatch.setattr('ops.ci.root_layout_guard.tracked_top_level_dirs', lambda _root: set(CANONICAL_ROOT_DIRS) | set(LEGACY_ROOT_DIRS) | {'brand_new'})
    assert find_disallowed_root_dirs(Path('.')) == ['brand_new']


# --- tests/ci/test_script_index_auto_regen.py ---

script_index_auto_regen__ROOT = Path(__file__).resolve().parents[2]

script_index_auto_regen__PIPELINE = script_index_auto_regen__ROOT / '.github' / 'workflows' / 'unified-pipeline.yml'

script_index_auto_regen__OPS = script_index_auto_regen__ROOT / '.github' / 'workflows' / 'ops-maintenance.yml'

def test_tier1_guards_are_split_into_honest_steps() -> None:
    """workflow-job-name ও script-index আলাদা-স্টেপ — combined-step ভুল-অ্যাট্রিবিউশন নিষিদ্ধ।"""
    raw = (script_index_auto_regen__PIPELINE.parent / 'ci-pr.yml').read_text(encoding='utf-8')
    assert 'Check workflow job names and generated script index' not in raw, 'combined-স্টেপ ফেরত এলে লগ আবার ভুল-পথ দেখাবে — স্প্লিট বজায় রাখো'
    assert 'run_all_guards.py' in raw

def test_auto_regen_job_is_wired() -> None:
    """ops-maintenance-এ auto-regen জব — স্টেল হলে auto-PR, নয়তো খোলা PR আটকে থাকে।"""
    raw = nightly_text()
    assert 'script-index-auto-regen:' in raw
    assert 'generate_script_index.py' in raw
    assert 'gh pr create' in raw

def test_guard_itself_is_wired_into_ci() -> None:
    """এই গার্ড পাইপলাইনের উভয় pytest-টিয়ারে ওয়্যার্ড-আছে কি না (#116-শ্রেণি)।"""
    raw = (script_index_auto_regen__PIPELINE.parent / 'ci-pr.yml').read_text(encoding='utf-8')
    assert 'tests/ci/test_small_guards.py' in raw


# --- tests/ci/test_tiny_brain_changed_files.py ---

def test_zero_file_pr_returns_empty_list_without_api_calls():

    def _boom(url: str):
        raise AssertionError(f'unexpected API call for 0-file diff: {url}')
    assert guard._changed_files('repos/r/pulls/1', 0, _boom) == []

def test_invalid_counts_still_fail_closed():
    for bad in (-1, 3001, None, '0', 3.0):
        try:
            guard._changed_files('repos/r/pulls/1', bad, lambda url: [])
        except guard.BlockLanding as exc:
            assert 'changed_paths_incomplete' in str(exc)
        else:
            raise AssertionError(f'count={bad!r} should fail closed')

def test_page_length_mismatch_still_fails_closed():
    try:
        guard._changed_files('repos/r/pulls/1', 1, lambda url: [])
    except guard.BlockLanding as exc:
        assert 'changed_paths_incomplete' in str(exc)
    else:
        raise AssertionError('short page should fail closed')


# --- tests/ci/test_tiny_brain_experience_contract.py ---

tiny_brain_experience_contract__ROOT = Path(__file__).resolve().parents[2]

tiny_brain_experience_contract__TOWER_TOOLS = tiny_brain_experience_contract__ROOT / 'infra/mcp-control-plane/src/tools/tiny_brain.tools.ts'

tiny_brain_experience_contract__BRAIN_SCHEMAS = tiny_brain_experience_contract__ROOT / 'apps/core/services/brain/schemas.py'

def test_tiny_brain_experience_decision_id_is_required_in_tower_and_brain() -> None:
    tower_src = tiny_brain_experience_contract__TOWER_TOOLS.read_text(encoding='utf-8')
    brain_src = tiny_brain_experience_contract__BRAIN_SCHEMAS.read_text(encoding='utf-8')
    m = re.search('"tiny_brain\\.experience"[\\s\\S]{0,2500}?decision_id:\\s*([^\\n]+)', tower_src)
    assert m is not None, 'decision_id field missing from tiny_brain.experience tool schema'
    decl = m.group(1)
    assert 'z.string().uuid()' in decl, f'unexpected decision_id validator: {decl}'
    # বাংলা মন্তব্য (#3147 follow-up): চুক্তির দুই বৈধ অবস্থা —
    #  (A) schema-required (z.string().uuid() এবং .optional() নেই), অথবা
    #  (B) schema-optional (disabled-টাওয়ারে সৎ DISABLED envelope reachable রাখতে) —
    #      তখন অবশ্যই verbatim-forward: থাকলে as-is পাঠানো, না থাকলে কী-ই বসানো হয় না।
    #      Brain-ই authoritative (HTTP 422 সৎভাবে পৃষ্ঠে); Tower কখনো fabrication করে না।
    if '.optional()' in decl:
        assert '...(decision_id ? { decision_id } : {})' in tower_src, (
            'optional decision_id must forward verbatim (never fabricated) — '
            'expected spread-forward pattern in tower tool source'
        )
    bm = re.search('class ExperienceRecordRequest[\\s\\S]{0,1200}?decision_id:\\s*([^\\n]+)', brain_src)
    assert bm is not None, 'decision_id missing from ExperienceRecordRequest in brain/schemas.py'
    assert 'UUID' in bm.group(1), f'unexpected Brain decision_id type: {bm.group(1)}'


# --- tests/ci/test_wiring_atlas_fail_closed.py ---

wiring_atlas_fail_closed__ROOT = Path(__file__).resolve().parents[2]

def test_cli_fails_closed_when_pyyaml_is_unavailable() -> None:
    code = "import sys; sys.modules['yaml'] = None\nfrom ops.ops.wiring_atlas import main\nraise SystemExit(main())\n"
    result = subprocess.run([sys.executable, '-c', code, '--check'], cwd=wiring_atlas_fail_closed__ROOT, capture_output=True, text=True, check=False, timeout=30)
    assert result.returncode == 2
    assert 'PyYAML is required' in result.stderr
    assert 'zero services' not in result.stdout
    assert 'Services Mapped: 0' not in result.stdout

def test_empty_service_mapping_is_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    registry_path = tmp_path / 'service_registry.yaml'
    registry_path.write_text('services: {}\n', encoding='utf-8')
    monkeypatch.setitem(sys.modules, 'yaml', SimpleNamespace(safe_load=lambda _text: {'services': {}}))
    with pytest.raises(RuntimeError, match="non-empty 'services' mapping"):
        wiring_atlas.load_service_registry(registry_path)

def test_missing_service_registry_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match='Service registry is missing'):
        wiring_atlas.load_service_registry(tmp_path / 'missing.yaml')

