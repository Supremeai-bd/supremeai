"""Shrink Batch 2d: consolidated small root tests/ guard tests (45 files -> 1).

Mechanical AST merge of the <50-line tests/test_*.py files (section headers
below). Test function/class names preserved (110 tests); module-level
helpers/constants namespaced per source file; colliding imported names
aliased per file; fixture names kept; per-file __main__ blocks dropped
(pytest is the runner). Preamble path-setup statements hoisted.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


import importlib.util

ai_auto_approver__REPO_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ai_auto_approver__REPO_ROOT / 'ops' / 'ci'))

kaggle_learning_bridge__HERE = Path(__file__).resolve().parent

kaggle_learning_bridge__REPO_ROOT = kaggle_learning_bridge__HERE.parent

sys.path.insert(0, str(kaggle_learning_bridge__REPO_ROOT / 'ops' / 'ci'))

meta_cognitive_intent__REPO_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(meta_cognitive_intent__REPO_ROOT))

sys.path.insert(0, str(meta_cognitive_intent__REPO_ROOT / 'core'))

rbac_repo_guard__ROOT = Path(__file__).resolve().parents[1]

rbac_repo_guard__spec = importlib.util.spec_from_file_location('rbac', rbac_repo_guard__ROOT / 'apps' / 'gateway' / 'services' / 'rbac.py')

rbac_repo_guard__rbac = importlib.util.module_from_spec(rbac_repo_guard__spec)

rbac_repo_guard__spec.loader.exec_module(rbac_repo_guard__rbac)

schema_contract__REPO_ROOT = Path(__file__).resolve().parents[1]

schema_contract__SCRIPT = schema_contract__REPO_ROOT / 'ops' / 'ci' / 'schema_contract.py'

sys.path.insert(0, str(schema_contract__REPO_ROOT / 'ops' / 'ci'))

import unittest

from core.orchestration.plan_act import PlanActController, PlanStep

from core.policy.profiles import Profile, ProfileRegistry, deep_merge, default_catalog

import tempfile

from unittest import mock

import sqlite3

import ai_auto_approver as approver

from ops.ci.annotations_census_guard import _self_test as annotations_census_guard___self_test

import json

from ops.ci.b2_shim_inventory import _self_test as b2_shim_inventory___self_test, collect_shims, import_aliases

import core

from ops.ci.create_cross_repo_patch import sanitize_slug

from ops.ci.dependency_parasite_guard import audit_dependencies, audit_package_json_text, audit_requirements_text, parse_requirements

from ops.ci.frontend_performance_guard import check_app_code_splitting, self_test as frontend_performance_guard__self_test

import re

import kaggle_learning_bridge as klb

from ops.ci.mcp_registry_publisher import build_server_json, run_self_test as mcp_registry_publisher__run_self_test, validate_server_json_schema

from ops.ci.memory_consolidation_guard import audit_memory, find_contradictions, find_exact_duplicates, find_near_duplicates, load_input as memory_consolidation_guard__load_input

from core.adaptive_engine.intent_parser import IntentParser

import subprocess

from ops.ci.mission_control_status import aggregate, load_input as mission_control_status__load_input, render_markdown

import pytest

from ops.agents.automation_watchdog import evaluate

from ops.agents.credential_manager import FORBIDDEN_ENV_KEYS, CredentialError, build_scoped_env

from ops.ci.production_release_gate import REQUIRED_FIELDS, evaluate_all, main, render_markdown_report, self_test as production_release_gate__self_test

import schema_contract as contract

from ops.ci.secret_scanner_policy import scan_paths, scan_text

from core.middleware.security import SECURITY_HEADERS as CORE_HEADERS

from gateway.middleware.security_headers import SECURITY_HEADERS as GATEWAY_HEADERS

from ops.ci.tower_read_file_artifact_probe import run_self_test as tower_read_artifact_probe__run_self_test

from ops.ci import tracker_freshness as tracker

from core.url_policy import host_literal_is_blocked

from unittest.mock import Mock

import httpx

from core.api.routes.webhooks_outbound import get_current_user_token, router

from fastapi import FastAPI

from fastapi.testclient import TestClient

from ops.ci.verdict_plane_gap_probe import _self_test as verdict_plane_gap_probe___self_test


# --- tests/test_adoption_plan_act.py ---

class TestPlanActUI(unittest.TestCase):

    def test_non_destructive_plan_can_act_after_present(self):
        ran = []
        ctl = PlanActController({'read': lambda a: ran.append(a) or 'ok'})
        ctl.present_plan([PlanStep('পড়ো', 'read', {'f': 'x'})])
        self.assertEqual(ctl.state, 'ready')
        records = ctl.act()
        self.assertEqual(records[0].status, 'done')
        self.assertEqual(ctl.state, 'done')

    def test_destructive_requires_approve(self):
        ran = []
        ctl = PlanActController({'delete': lambda a: ran.append(a)})
        ctl.present_plan([PlanStep('মুছো', 'delete', {}, destructive=True)])
        self.assertEqual(ctl.state, 'awaiting_approval')
        with self.assertRaises(PermissionError):
            ctl.act()
        self.assertEqual(ran, [])
        ctl.approve()
        ctl.act()
        self.assertEqual(len(ran), 1)

    def test_reject_skips_everything(self):
        ctl = PlanActController({'t': lambda a: 'ok'})
        ctl.present_plan([PlanStep('কিছু', 't', {}, destructive=True)])
        ctl.reject()
        self.assertEqual(ctl.state, 'rejected')
        self.assertTrue(all((r.status == 'skipped' for r in ctl.records)))

    def test_step_failure_stops_rest(self):

        def boom(args):
            raise RuntimeError('ভেঙেছে')
        ctl = PlanActController({'ok_tool': lambda a: 'ok', 'bad': boom})
        ctl.present_plan([PlanStep('১', 'ok_tool'), PlanStep('২', 'bad'), PlanStep('৩', 'ok_tool')])
        records = ctl.act()
        self.assertEqual([r.status for r in records], ['done', 'failed', 'skipped'])
        self.assertEqual(ctl.state, 'failed')


# --- tests/test_adoption_profiles.py ---

class TestProfiles(unittest.TestCase):

    def test_deep_merge_override_wins(self):
        base = {'a': 1, 'nested': {'x': 1, 'y': 2}}
        out = deep_merge(base, {'nested': {'y': 99}, 'b': 2})
        self.assertEqual(out['nested'], {'x': 1, 'y': 99})
        self.assertEqual(base['nested']['y'], 2)

    def test_layered_profile_chain(self):
        reg = ProfileRegistry()
        reg.register(Profile('base', {'model': 'm1', 'ui': {'theme': 'dark'}}, ['health_read']))
        reg.register(Profile('web', {'ui': {'theme': 'light'}}, ['chat']))
        reg.register(Profile('sdk', {}, ['api']))
        cfg, caps = reg.resolve(['base', 'web'])
        self.assertEqual(cfg['model'], 'm1')
        self.assertEqual(cfg['ui']['theme'], 'light')
        self.assertEqual(caps, ['health_read', 'chat'])
        with self.assertRaises(KeyError):
            reg.resolve(['ghost'])

    def test_plugin_catalog_never_contains_secrets(self):
        cat = default_catalog()
        rows = cat.list_plugins()
        ids = {r['id'] for r in rows}
        self.assertTrue({'github', 'telegram', 'web-search', 'google-drive', 'notion'} <= ids)
        for r in rows:
            for f in r['credentialFields']:
                self.assertIn('env_ref', f)


# --- tests/test_adoption_sandbox_providers.py ---

class TestEnvVaultAndSandboxProviders(unittest.TestCase):

    def test_env_vault_resolve_and_describe_no_secret(self):
        from core.security.env_vault import EnvVaultAdapter
        vault = EnvVaultAdapter({'OPENAI': 'sk-env-secret-999'})
        self.assertEqual(vault.resolve('openai'), 'sk-env-secret-999')
        self.assertNotIn('sk-env-secret', str(vault.describe('openai').to_public_dict()))

    def test_bwrap_unavailable_raises_loudly(self):
        from core.policy.capability_seam import SandboxTier
        from core.sandbox.providers import BwrapProvider, SandboxEnforcementUnavailable
        with mock.patch('core.sandbox.providers.shutil.which', return_value=None):
            with self.assertRaises(SandboxEnforcementUnavailable):
                BwrapProvider('/tmp').run(['ls'], SandboxTier.READ_ONLY, '/tmp')

    def test_bwrap_available_builds_unshare_argv(self):
        from core.policy.capability_seam import SandboxTier
        from core.sandbox.providers import BwrapProvider
        fake_completed = mock.Mock(returncode=0, stdout='hi', stderr='')
        with tempfile.TemporaryDirectory() as td, mock.patch('core.sandbox.providers.shutil.which', return_value='/usr/bin/bwrap'), mock.patch('core.sandbox.providers.subprocess.run', return_value=fake_completed) as run_mock:
            BwrapProvider(td).run(['ls', '.'], SandboxTier.READ_ONLY, td)
            argv = run_mock.call_args[0][0]
            self.assertEqual(argv[0], 'bwrap')
            self.assertIn('--unshare-all', argv)
            self.assertIn(td, argv)


# --- tests/test_adoption_session_sqlite.py ---

class TestSQLiteSessionStore(unittest.TestCase):

    def test_sqlite_roundtrip_and_resume(self):
        from core.policy.capability_seam import SandboxTier
        from core.session_events.event_log import AppendOnlySessionLog
        from core.session_events.sqlite_store import SQLiteEventStore
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 'events.db'
            log1 = AppendOnlySessionLog(SQLiteEventStore(db))
            log1.append('s9', 'turn/start')
            log1.append('s9', 'todo/upsert', {'id': 't1', 'text': 'sqlite-এ টেকে'})
            log2 = AppendOnlySessionLog(SQLiteEventStore(db))
            proj = log2.replay('s9')
            self.assertEqual(proj.todos, {'t1': 'sqlite-এ টেকে'})
            ev = log2.append('s9', 'turn/end', {'status': 'success'})
            self.assertEqual(ev.seq, 3)

    def test_duplicate_seq_rejected_by_db(self):
        from core.session_events.event_log import SessionEvent
        from core.session_events.sqlite_store import SQLiteEventStore
        store = SQLiteEventStore(':memory:')
        ev = SessionEvent(seq=1, session_id='s', type='turn/start', payload={}, ts=1.0)
        store.append(ev)
        with self.assertRaises(sqlite3.IntegrityError):
            store.append(ev)


# --- tests/test_adoption_ssot_provider.py ---

class TestSSOTProvider(unittest.TestCase):

    def _def(self, **kw):
        from core.policy.capability_seam import CapabilityDefinition
        return CapabilityDefinition(name='x_tool', **kw)

    def test_ssot_deny_wins(self):
        from core.policy.ssot_provider import SSOTPolicyProvider
        p = SSOTPolicyProvider(lambda key: {'effect': 'deny'})
        d = p.decide(self._def(), frozenset({'*'}))
        self.assertFalse(d.allowed)

    def test_ssot_unavailable_fail_closed(self):
        from core.policy.ssot_provider import SSOTPolicyProvider

        def broken(key):
            raise ConnectionError('SSOT down')
        p = SSOTPolicyProvider(broken)
        d = p.decide(self._def(required_scope='s:read'), frozenset({'s:read'}))
        self.assertFalse(d.allowed)
        self.assertIn('fail-closed', d.reason)

    def test_no_dynamic_rule_uses_baseline(self):
        from core.policy.ssot_provider import SSOTPolicyProvider
        p = SSOTPolicyProvider(lambda key: None)
        self.assertTrue(p.decide(self._def(required_scope='s:read'), frozenset({'s:read'})).allowed)
        self.assertFalse(p.decide(self._def(required_scope='s:read'), frozenset()).allowed)


# --- tests/test_ai_auto_approver.py ---

def ai_auto_approver___pr(*checks):
    return {'statusCheckRollup': list(checks)}

def test_green_rollup_is_green():
    assert approver._checks_green(ai_auto_approver___pr({'conclusion': 'SUCCESS'}, {'conclusion': 'SKIPPED'}))

def test_empty_rollup_is_not_green():
    assert not approver._checks_green(ai_auto_approver___pr())

def test_pending_check_is_not_green():
    assert not approver._checks_green(ai_auto_approver___pr({'conclusion': 'SUCCESS'}, {'conclusion': None}))

def test_failure_blocks_approval():
    assert not approver._checks_green(ai_auto_approver___pr({'conclusion': 'SUCCESS'}, {'conclusion': 'FAILURE'}))
    assert not approver._checks_green(ai_auto_approver___pr({'conclusion': 'CANCELLED'}))

def test_neutral_and_skipped_are_accepted_but_timed_out_is_not():
    assert approver._checks_green(ai_auto_approver___pr({'conclusion': 'NEUTRAL'}))
    assert not approver._checks_green(ai_auto_approver___pr({'conclusion': 'TIMED_OUT'}))


# --- tests/test_annotations_census_guard.py ---

class TestAnnotationsCensusGuard(unittest.TestCase):

    def test_self_test(self):
        self.assertEqual(annotations_census_guard___self_test(), 0)


# --- tests/test_architecture_gap_dispositions.py ---

architecture_gap_dispositions__ROOT = Path(__file__).resolve().parents[1]

architecture_gap_dispositions__BASELINES = (architecture_gap_dispositions__ROOT / 'ops/ops/architecture_gap_baseline.json', architecture_gap_dispositions__ROOT / 'infra/mcp-control-plane/architecture_gap_baseline.json')

def architecture_gap_dispositions___load(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))

def test_baseline_copies_are_identical():
    first, second = architecture_gap_dispositions__BASELINES
    assert first.read_bytes() == second.read_bytes(), 'architecture_gap_baseline copies drifted (ops/ops vs infra/mcp-control-plane)'

def test_every_unreachable_module_has_a_disposition():
    for path in architecture_gap_dispositions__BASELINES:
        data = architecture_gap_dispositions___load(path)
        unreachable = set(data.get('unreachable_modules') or [])
        dispositions = data.get('dispositions') or {}
        assert set(dispositions) == unreachable, f'{path.name}: dispositions must cover exactly the frozen unreachable set'
        for module, entry in dispositions.items():
            assert (entry.get('disposition') or '').strip(), f'{module}: empty disposition class'
            assert (entry.get('evidence') or '').strip(), f'{module}: empty evidence'


# --- tests/test_b2_shim_inventory.py ---

def test_detectors_fire_on_synthetic_fixtures():
    assert b2_shim_inventory___self_test() == 0

def test_short_name_aliases_are_considered():
    aliases = import_aliases('core/brain/api_router.py')
    assert 'core.brain.api_router' in aliases
    assert 'brain.api_router' in aliases

def test_inventory_never_claims_more_than_it_can_prove():
    """Every reported shim must be a real file and carry at least one import."""
    shims = collect_shims()
    assert shims, 'inventory found nothing — the detector has regressed'
    for shim in shims:
        assert shim.module, shim.path
        assert shim.exported or shim.refs >= 0


# --- tests/test_core_exports.py ---

def test_every_all_entry_is_importable():
    for name in core.__all__:
        value = getattr(core, name)
        assert value is not None or name in core._EVOLUTION_LAZY_EXPORTS or name in core._QA_LAZY_EXPORTS, f'core.{name} is permanently-None while listed in __all__ (#1347 invariant)'

def test_deleted_symbols_are_gone():
    import pytest
    for dead in ('DigitalTwinWorldModel', 'get_digital_twin_model', 'FLConfig', 'AggregationMethod', 'MathematicalReasoningEngine', 'TheoryOfMindSystem', 'ToMConfig', 'ToMLevel', 'TemporalAbstractionSystem', 'TemporalAbstractionConfig', 'TemporalGranularity'):
        assert dead not in core.__all__
        with pytest.raises(AttributeError):
            getattr(core, dead)


# --- tests/test_create_cross_repo_patch.py ---

def test_sanitize_slug():
    assert sanitize_slug('My Feature Slug!') == 'my-feature-slug'
    assert sanitize_slug('sync/api_types--v2') == 'sync-api_types-v2'
    assert sanitize_slug('---') == 'patch'
    assert sanitize_slug('update-endpoints') == 'update-endpoints'


# --- tests/test_dependency_parasite_guard.py ---

def test_parse_requirements() -> None:
    deps = parse_requirements('requests==2.31.0\n# comment\nflask>=2.0\n')
    assert len(deps) == 2
    assert deps[0]['name'] == 'requests'

def test_unpinned_flagged() -> None:
    errs = audit_requirements_text('requests\n')
    assert any(('unpinned' in e for e in errs))

def test_duplicate_flagged() -> None:
    errs = audit_requirements_text('requests==1.0\nrequests==2.0\n')
    assert any(('duplicate' in e for e in errs))

def test_parasite_package_flagged() -> None:
    errs = audit_package_json_text(json.dumps({'dependencies': {'event-stream': '3.3.6'}}))
    assert any(('parasitic' in e for e in errs))

def test_clean_passes() -> None:
    assert audit_requirements_text('requests==2.31.0\nflask>=2.0\n') == []
    assert audit_package_json_text(json.dumps({'dependencies': {'lodash': '^4.0.0'}})) == []

def test_scan_paths_via_main_not_needed(tmp_path: Path) -> None:
    deps = [{'name': 'a', 'spec': ''}, {'name': 'a', 'spec': '1.0'}]
    errs = audit_dependencies(deps)
    assert len(errs) >= 2


# --- tests/test_frontend_performance_guard.py ---

class TestFrontendPerformanceGuard(unittest.TestCase):

    def test_self_test(self):
        self.assertTrue(frontend_performance_guard__self_test())

    def test_active_app_tsx(self):
        # বাংলা মন্তব্য (#3101): dead studio/ পাথ → লাইভ public-mirror/ পাথ; skip সরানো হয়েছে —
        # পাথ না পাওয়া গেলে টেস্ট এখন জোরে ব্যর্থ হবে (নীরব কভারেজ-হানি প্রতিরোধ)।
        app_path = Path('public-mirror/src/App.tsx')
        assert app_path.exists(), (
            'public-mirror/src/App.tsx not found in repository root — '
            'frontend performance guard লাইভ-ট্রি যাচাই ফের অন্ধ হয়ে গেছে; পাথ রিম্যাপ করুন'
        )
        content = app_path.read_text(encoding='utf-8')
        violations = check_app_code_splitting(content)
        self.assertEqual(violations, [], f'Performance violations found: {violations}')


# --- tests/test_guard_root_liveness.py ---

guard_root_liveness__REPO_ROOT = Path(__file__).resolve().parent.parent

def guard_root_liveness___load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, guard_root_liveness__REPO_ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def test_retry_ratchet_roots_all_exist() -> None:
    mod = guard_root_liveness___load('hrr_liveness', 'tests/test_no_new_handrolled_retry.py')
    missing = [r for r in mod.ROOTS if not (guard_root_liveness__REPO_ROOT / r).is_dir()]
    assert not missing, f'hand-rolled-retry ratchet এখন মৃত ROOTS স্ক্যান করছে: {missing}'

def test_pricing_loader_ratchet_roots_all_exist() -> None:
    mod = guard_root_liveness___load('pld_liveness', 'tests/test_no_new_pricing_loader_duplicates.py')
    missing = [r for r in mod.ROOTS if not (guard_root_liveness__REPO_ROOT / r).is_dir()]
    assert not missing, f'pricing-loader ratchet এখন মৃত ROOTS স্ক্যান করছে: {missing}'

def test_silent_failure_guard_scan_dirs_exist() -> None:
    src = (guard_root_liveness__REPO_ROOT / 'ops' / 'ci' / 'silent_failure_guard.py').read_text(encoding='utf-8')
    m = re.search('scan_dirs = \\[(.+?)\\]', src, re.S)
    assert m, 'silent_failure_guard.py-তে scan_dirs literal পাওয়া যায়নি'
    for element in m.group(1).split(','):
        parts = re.findall('"([^"]+)"', element)
        if not parts:
            continue
        joined = '/'.join(parts)
        assert (guard_root_liveness__REPO_ROOT / joined).is_dir(), f'silent_failure_guard-এর scan_dirs এখন না-থাকা পথ: {joined} — গার্ড vacuous-green'


# --- tests/test_kaggle_learning_bridge.py ---

class TestKaggleLearningBridge(unittest.TestCase):

    def test_self_test_passes(self):
        code = klb.run_self_test()
        self.assertEqual(code, 0)

    def test_auth_header_parsing(self):
        basic = klb.parse_kaggle_auth('user:key')
        self.assertTrue(basic.startswith('Basic '))
        bearer = klb.parse_kaggle_auth('KGAT_123456789')
        self.assertTrue(bearer.startswith('Bearer '))

    def test_distillation_structure(self):
        engine = klb.KaggleLearningEngine(tokens=['mock:key'])
        raw = {'experiment_name': 'Quantization Benchmark', 'hypothesis': '4-bit AWQ provides lower perplexity loss than GGUF Q4_K_M for agent tool calling', 'metrics': {'tool_call_accuracy': 0.94}, 'why_it_worked': 'AWQ protects salient weights identified via activation outliers.', 'why_alternatives_failed': ['Naive round-to-nearest quantization destroyed json syntax validity'], 'anti_patterns_discovered': ['Never quantize attention norm layers in function calling models'], 'distilled_heuristics': ['Use AWQ for high precision tool JSON generation']}
        res = engine.distill_why_knowledge(raw)
        self.assertEqual(res['experiment'], 'Quantization Benchmark')
        self.assertIn('salient weights', res['causal_mechanism']['why_this_design_succeeded'])
        self.assertEqual(len(res['causal_mechanism']['why_alternatives_failed']), 1)
        self.assertEqual(len(res['distilled_heuristics_for_agents']), 1)


# --- tests/test_legacy_bridge_workflows_removed.py ---

legacy_bridge_workflows_removed__REPO_ROOT = Path(__file__).resolve().parents[1]

legacy_bridge_workflows_removed__LEGACY = ['auto-bridge-order.yml', 'merge-gate.yml']

def test_legacy_bridge_workflows_removed():
    wf = legacy_bridge_workflows_removed__REPO_ROOT / '.github' / 'workflows'
    for name in legacy_bridge_workflows_removed__LEGACY:
        assert not (wf / name).exists(), f'legacy workflow must stay removed: {name}'


# --- tests/test_mcp_registry_publisher.py ---

def test_mcp_registry_publisher_self_test():
    assert mcp_registry_publisher__run_self_test() == 0

def test_server_json_conformance():
    server = build_server_json()
    assert server['$schema'] == 'https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json'
    assert server['name'] == 'org.supremeai/control-tower'
    assert len(server['description']) <= 100
    assert server['version'] == '1.0.0'
    assert len(server['remotes']) > 0
    assert server['remotes'][0]['type'] == 'streamable-http'
    errs = validate_server_json_schema(server)
    assert len(errs) == 0

def test_server_json_validation_rejections():
    broken = build_server_json()
    del broken['name']
    errs = validate_server_json_schema(broken)
    assert any(('name' in e for e in errs))
    bad_prefix = build_server_json()
    bad_prefix['name'] = 'unprefixed-name'
    errs = validate_server_json_schema(bad_prefix)
    assert any(('domain-prefixed' in e for e in errs))


# --- tests/test_memory_consolidation_guard.py ---

def test_clean_memory() -> None:
    entries = [{'key': 'a', 'text': 'hello'}, {'key': 'b', 'text': 'world'}]
    assert audit_memory(entries)['ok'] is True

def test_exact_duplicate() -> None:
    entries = [{'key': 'a', 'text': 'x'}, {'key': 'a', 'text': 'x'}]
    assert find_exact_duplicates(entries)

def test_contradiction() -> None:
    entries = [{'key': 'a', 'text': 'v1'}, {'key': 'a', 'text': 'v2'}]
    assert find_contradictions(entries)

def test_near_duplicate() -> None:
    entries = [{'key': 'a', 'text': 'same'}, {'key': 'b', 'text': 'same'}]
    assert find_near_duplicates(entries)

def test_load_input(tmp_path: Path) -> None:
    p = tmp_path / 'm.json'
    p.write_text(json.dumps({'entries': [{'key': 'a', 'text': 't'}]}), encoding='utf-8')
    assert len(memory_consolidation_guard__load_input(str(p))) == 1


# --- tests/test_meta_cognitive_intent.py ---

class _Router:
    pass

def test_destructive_routes_to_human_admin():
    p = IntentParser(model_router=_Router())
    r = p.parse_meta_cognition('Drop database and delete production backups')
    assert r.delegation_target == 'human_admin'
    assert r.is_destructive_or_sensitive is True

def test_training_routes_to_kaggle():
    p = IntentParser(model_router=_Router())
    r = p.parse_meta_cognition('Fine-tune Llama with LoRA')
    assert r.delegation_target == 'kaggle_gpu'

def test_local_task_routes_to_self():
    p = IntentParser(model_router=_Router())
    r = p.parse_meta_cognition('Add type hint to parse_tokens')
    assert r.delegation_target == 'self'
    assert r.can_solve_locally is True


# --- tests/test_migration_contract.py ---

migration_contract__REPO_ROOT = Path(__file__).resolve().parents[1]

migration_contract__SCRIPT = migration_contract__REPO_ROOT / 'ops' / 'ci' / 'migration_contract.py'

def test_guard_passes_on_the_live_tree():
    result = subprocess.run([sys.executable, str(migration_contract__SCRIPT)], cwd=migration_contract__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-1500:]


# --- tests/test_mirror_drift_guard.py ---

mirror_drift_guard__REPO_ROOT = Path(__file__).resolve().parents[1]

mirror_drift_guard__SCRIPT = mirror_drift_guard__REPO_ROOT / 'ops/ci/mirror_drift_guard.py'

def test_mirror_drift_guard_harness_passes():
    result = subprocess.run([sys.executable, str(mirror_drift_guard__SCRIPT), '--self-test'], cwd=mirror_drift_guard__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


# --- tests/test_mission_control_status.py ---

def test_green() -> None:
    r = aggregate([{'name': 'a', 'ok': True}, {'name': 'b', 'ok': True}])
    assert r['status'] == 'GREEN' and r['ok'] is True

def test_red() -> None:
    r = aggregate([{'name': 'a', 'ok': False}])
    assert r['status'] == 'RED' and r['failed'] == ['a']

def test_empty_unknown() -> None:
    assert aggregate([])['status'] == 'UNKNOWN'

def test_markdown() -> None:
    assert 'GREEN' in render_markdown(aggregate([{'name': 'a', 'ok': True}]))

def test_mission_control_status_load_input(tmp_path: Path) -> None:
    p = tmp_path / 'g.json'
    p.write_text(json.dumps({'gates': [{'name': 'a', 'ok': True}]}), encoding='utf-8')
    assert len(mission_control_status__load_input(str(p))) == 1


# --- tests/test_no_core_browser_duplicate.py ---

no_core_browser_duplicate__REPO_ROOT = Path(__file__).resolve().parents[1]

def test_core_browser_not_present():
    assert not (no_core_browser_duplicate__REPO_ROOT / 'apps' / 'core' / 'browser').exists(), 'core/browser duplicate must not reappear (#1396)'


# --- tests/test_p0_autonomous_agent_bus.py ---

def test_build_scoped_env_least_privilege():
    """Verify least-privilege scoping and forbidden keys rejection."""
    scoped = build_scoped_env(role='coder', token='gh_test_token_123', agent_name='agent-coder-1', slot='agent-1', repo='Supremeai-bd/supremeai', base_env={'INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET': 'should_be_dropped', 'CUSTOM_ALLOWED': 'drop'})
    assert scoped['GH_REPO'] == 'Supremeai-bd/supremeai'
    assert scoped['AGENT_ROLE'] == 'coder'
    assert scoped['AGENT_NAME'] == 'agent-coder-1'
    assert scoped['AGENT_SLOT'] == 'agent-1'
    assert scoped['GH_TOKEN'] == 'gh_test_token_123'
    assert 'INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET' not in scoped
    assert not set(scoped) & FORBIDDEN_ENV_KEYS
    with pytest.raises(CredentialError, match='no scoped env contract for role'):
        build_scoped_env(role='unknown-rogue-role')

def test_watchdog_evaluate_healthy():
    """Verify watchdog evaluation reports no findings when heartbeats are fresh."""
    now = 1000000.0
    obs = {'heartbeats': [{'name': 'loop', 'last_seen_epoch': now - 100}], 'claims': [], 'evaluator': {'name': 'evaluator', 'last_success_epoch': now - 200}}
    findings = evaluate(obs, now)
    assert findings == []


# --- tests/test_phase0_tiny_brain_cut.py ---

phase0_tiny_brain_cut__ENDPOINTS_HEALTH = Path('apps/core/api/routes/admin_dashboard/endpoints_health.py')

phase0_tiny_brain_cut__GENERATOR = Path('apps/core/scripts/tiny_brain_dataset_generator.py')

def test_dead_hf_probe_is_gone():
    assert not phase0_tiny_brain_cut__GENERATOR.exists(), '5-seed tiny-brain dataset generator was hard-cut (Rule 12)'
    src = phase0_tiny_brain_cut__ENDPOINTS_HEALTH.read_text(encoding='utf-8')
    assert 'hf.space' not in src
    assert 'TINY_BRAIN_URL' not in src
    assert '/shadow-hf/status' not in src
    assert '/shadow-hf/top-ai-refresh' not in src

def test_disabled_kaggle_stub_and_health_map_survive():
    src = phase0_tiny_brain_cut__ENDPOINTS_HEALTH.read_text(encoding='utf-8')
    assert '/shadow-hf/kaggle-rotate' not in src
    assert '/health-map' in src
    assert 'import httpx' not in src


# --- tests/test_production_release_gate.py ---

class TestProductionReleaseGate(unittest.TestCase):

    def test_self_test_passes(self) -> None:
        self.assertEqual(production_release_gate__self_test(), 0)

    def test_evaluate_all_passes_on_live_repo(self) -> None:
        report = evaluate_all()
        self.assertTrue(report['all_passed'], f"Failed capabilities: {report['capabilities']}")
        self.assertEqual(report['passed'], report['total'])
        for cap in report['capabilities']:
            for field in REQUIRED_FIELDS:
                self.assertIn(field, cap)
                self.assertTrue(cap[field], f"Field {field} empty on {cap['capability_id']}")

    def test_render_markdown_contains_bangla_summary_and_table(self) -> None:
        report = evaluate_all()
        md = render_markdown_report(report)
        self.assertIn('সকাল ১০:০০টার হেলথ', md)
        self.assertIn('upstash-redis-pool', md)
        self.assertIn('schema-drift-and-readiness', md)

    def test_cli_check_returns_zero(self) -> None:
        self.assertEqual(main(['--check']), 0)


# --- tests/test_public_surface_guard.py ---

public_surface_guard__REPO_ROOT = Path(__file__).resolve().parents[1]

public_surface_guard__SCRIPT = public_surface_guard__REPO_ROOT / 'ops' / 'ci' / 'public_surface_guard.py'

public_surface_guard__MANIFEST = public_surface_guard__REPO_ROOT / 'ops' / 'ci' / 'public_surface_manifest.txt'

def test_manifest_exists():
    assert public_surface_guard__MANIFEST.is_file(), 'public surface manifest is missing'

def test_guard_passes_against_the_committed_manifest():
    result = subprocess.run([sys.executable, str(public_surface_guard__SCRIPT), '--manifest', str(public_surface_guard__MANIFEST)], cwd=public_surface_guard__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


# --- tests/test_rbac_repo_guard.py ---

def test_roles():
    assert rbac_repo_guard__rbac.has_permission('admin', 'delete') is True
    assert rbac_repo_guard__rbac.has_permission('admin', 'manage_keys') is True
    assert rbac_repo_guard__rbac.has_permission('operator', 'write') is True
    assert rbac_repo_guard__rbac.has_permission('operator', 'delete') is False
    assert rbac_repo_guard__rbac.has_permission('viewer', 'read') is True
    assert rbac_repo_guard__rbac.has_permission('viewer', 'write') is False
    assert rbac_repo_guard__rbac.has_permission('unknown', 'read') is False
    assert rbac_repo_guard__rbac.role_for('admin') is not None


# --- tests/test_readiness_contract.py ---

readiness_contract__REPO_ROOT = Path(__file__).resolve().parents[1]

readiness_contract__SCRIPT = readiness_contract__REPO_ROOT / 'ops/ci/readiness_contract.py'

def test_readiness_contract_harness_passes():
    result = subprocess.run([sys.executable, str(readiness_contract__SCRIPT), '--self-test'], cwd=readiness_contract__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


# --- tests/test_schema_contract.py ---

def test_migration_dirs_are_discovered():
    dirs = contract.find_migration_dirs()
    assert isinstance(dirs, list)

def test_find_file_returns_none_for_an_absent_name():
    assert contract.find_file('definitely-not-a-real-migration-2026.sql') is None

def test_schema_contract_guard_passes_on_the_live_tree():
    result = subprocess.run([sys.executable, str(schema_contract__SCRIPT)], cwd=schema_contract__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-1500:]


# --- tests/test_secret_graph_regen.py ---

secret_graph_regen__REPO_ROOT = Path(__file__).resolve().parents[1]

secret_graph_regen__SCRIPT = secret_graph_regen__REPO_ROOT / 'ops/ci/secret_graph_regen.py'

def test_secret_graph_regen_harness_passes():
    result = subprocess.run([sys.executable, str(secret_graph_regen__SCRIPT), '--self-test'], cwd=secret_graph_regen__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


# --- tests/test_secret_hygiene_guard.py ---

secret_hygiene_guard__REPO_ROOT = Path(__file__).resolve().parents[1]

secret_hygiene_guard__SCRIPT = secret_hygiene_guard__REPO_ROOT / 'ops/ci/secret_hygiene_guard.py'

def test_secret_hygiene_guard_harness_passes():
    result = subprocess.run([sys.executable, str(secret_hygiene_guard__SCRIPT), '--self-test'], cwd=secret_hygiene_guard__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


# --- tests/test_secret_naming_guard.py ---

secret_naming_guard__REPO_ROOT = Path(__file__).resolve().parents[1]

secret_naming_guard__SCRIPT = secret_naming_guard__REPO_ROOT / 'ops/ci/secret_naming_guard.py'

def test_secret_naming_guard_harness_passes():
    result = subprocess.run([sys.executable, str(secret_naming_guard__SCRIPT), '--self-test'], cwd=secret_naming_guard__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


# --- tests/test_secret_scanner_policy.py ---

def test_clean_text_no_findings() -> None:
    assert scan_text("x = 1\nname = 'hello'\n") == []

def test_github_pat_detected() -> None:
    token = 'gh' + 'p_' + 'A' * 36
    findings = scan_text(f'TOKEN={token}\n')
    assert any((f['rule'] == 'github_pat' for f in findings))

def test_private_key_detected() -> None:
    pk = '-----BEGIN RSA ' + 'PRIVATE KEY-----\nMIIE\n'
    findings = scan_text(pk)
    assert any((f['rule'] == 'private_key' for f in findings))

def test_aws_key_detected() -> None:
    token = 'AK' + 'IA0123456789ABCDEF'
    findings = scan_text(token)
    assert any((f['rule'] == 'aws_access_key' for f in findings))

def test_allowlist_suppresses() -> None:
    token = 'gh' + 'p_' + 'A' * 36
    findings = scan_text(f'TOKEN={token}\n', allowlist=['ghp_'])
    assert findings == []

def test_scan_paths_reports_files(tmp_path) -> None:
    clean = tmp_path / 'clean.py'
    clean.write_text('x = 1\n', encoding='utf-8')
    dirty = tmp_path / 'dirty.py'
    dirty.write_text('TOKEN=' + 'gh' + 'p_' + 'B' * 36 + '\n', encoding='utf-8')
    res = scan_paths([str(clean), str(dirty)])
    assert res['ok'] is False
    assert str(dirty) in res['files']
    assert str(clean) not in res['files']
    assert res['total'] >= 1


# --- tests/test_security_headers_surface_pin.py ---

security_headers_surface_pin__BASELINE = {'Strict-Transport-Security', 'X-Content-Type-Options', 'X-Frame-Options', 'Content-Security-Policy', 'Referrer-Policy', 'Permissions-Policy'}

security_headers_surface_pin__CORE_EXACT = security_headers_surface_pin__BASELINE | {'X-XSS-Protection'}

security_headers_surface_pin__GATEWAY_EXACT = security_headers_surface_pin__BASELINE

def test_core_surface_pins_baseline_header_set() -> None:
    assert set(CORE_HEADERS) == security_headers_surface_pin__CORE_EXACT
    assert CORE_HEADERS['X-Frame-Options'] == 'DENY'
    assert 'max-age=' in CORE_HEADERS['Strict-Transport-Security']
    assert "script-src 'self'" in CORE_HEADERS['Content-Security-Policy']

def test_gateway_surface_pins_baseline_header_set() -> None:
    assert set(GATEWAY_HEADERS) == security_headers_surface_pin__GATEWAY_EXACT
    assert GATEWAY_HEADERS['X-Frame-Options'] == 'DENY'
    assert 'max-age=' in GATEWAY_HEADERS['Strict-Transport-Security']
    assert GATEWAY_HEADERS['Content-Security-Policy'].startswith("default-src 'none'")

def test_both_surfaces_agree_on_shared_baseline_names() -> None:
    missing_core = security_headers_surface_pin__BASELINE - set(CORE_HEADERS)
    missing_gateway = security_headers_surface_pin__BASELINE - set(GATEWAY_HEADERS)
    assert not missing_core and (not missing_gateway), f'baseline header missing — core: {sorted(missing_core)}, gateway: {sorted(missing_gateway)}'


# --- tests/test_silent_failure_guard.py ---

silent_failure_guard__REPO_ROOT = Path(__file__).resolve().parents[1]

silent_failure_guard__SCRIPT = silent_failure_guard__REPO_ROOT / 'ops/ci/silent_failure_guard.py'

def test_silent_failure_guard_harness_passes():
    result = subprocess.run([sys.executable, str(silent_failure_guard__SCRIPT), '--check'], cwd=silent_failure_guard__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


# --- tests/test_skill_plane_parity_guard.py ---

skill_plane_parity_guard__REPO_ROOT = Path(__file__).resolve().parents[1]

skill_plane_parity_guard__SCRIPT = skill_plane_parity_guard__REPO_ROOT / 'ops/ci/skill_plane_parity_guard.py'

def test_skill_plane_parity_guard_harness_passes():
    result = subprocess.run([sys.executable, str(skill_plane_parity_guard__SCRIPT), '--self-test'], cwd=skill_plane_parity_guard__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


# --- tests/test_timeout_policy_guard.py ---

timeout_policy_guard__REPO_ROOT = Path(__file__).resolve().parents[1]

timeout_policy_guard__SCRIPT = timeout_policy_guard__REPO_ROOT / 'ops/ci/timeout_policy_guard.py'

def test_timeout_policy_guard_harness_passes():
    result = subprocess.run([sys.executable, str(timeout_policy_guard__SCRIPT), '--check'], cwd=timeout_policy_guard__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


# --- tests/test_top_ai_detector_deprecation.py ---

top_ai_detector_deprecation__REPO_ROOT = Path(__file__).resolve().parents[1]

top_ai_detector_deprecation__TARGET = 'top_ai_detector'

top_ai_detector_deprecation__ALLOWED_PREFIXES = ('tests/', 'core/llm/top_ai_detector.py')

top_ai_detector_deprecation__SKIP_DIRS = {'.git', 'node_modules', '__pycache__', '.venv', 'dist', 'build'}

def top_ai_detector_deprecation___iter_sources():
    for path in top_ai_detector_deprecation__REPO_ROOT.rglob('*.py'):
        rel = path.relative_to(top_ai_detector_deprecation__REPO_ROOT).as_posix()
        if any((part in top_ai_detector_deprecation__SKIP_DIRS for part in path.parts)):
            continue
        if rel.startswith(top_ai_detector_deprecation__ALLOWED_PREFIXES):
            continue
        yield (rel, path)

def test_no_production_import_of_the_deprecated_detector():
    pattern = re.compile(f'^\\s*(from\\s+\\S*{top_ai_detector_deprecation__TARGET}\\s+import|import\\s+\\S*{top_ai_detector_deprecation__TARGET}\\b)', re.MULTILINE)
    offenders = [rel for rel, path in top_ai_detector_deprecation___iter_sources() if pattern.search(path.read_text(encoding='utf-8', errors='replace'))]
    assert offenders == [], f'top_ai_detector is deprecated (see its module docstring). Either adopt it deliberately or delete it — do not wire a second health policy: {offenders}'

def test_docstring_declares_the_deprecation():
    text = (top_ai_detector_deprecation__REPO_ROOT / 'apps' / 'core' / 'llm' / 'top_ai_detector.py').read_text(encoding='utf-8')
    assert 'deprecated::' in text[:2000]


# --- tests/test_tower_read_artifact_probe.py ---

def test_module_self_test_smoke():
    assert tower_read_artifact_probe__run_self_test() == 0


# --- tests/test_tracker_freshness.py ---

def test_scan_detects_heading_missing_file_and_size_drift(tmp_path):
    (tmp_path / 'server.ts').write_text('line\n' * 100, encoding='utf-8')
    doc = tmp_path / 'tracker.md'
    doc.write_text('# ✅ Completed\nserver.ts ২০০ লাইন\nmissing.py 100 lines\n', encoding='utf-8')
    findings = tracker.scan_tracker(doc)
    assert {f['kind'] for f in findings} == {'done-heading', 'size-drift', 'file-missing'}
    drift = next((f for f in findings if f['kind'] == 'size-drift'))
    assert drift['claimed'] == 200 and drift['actual'] == 100

def test_missing_tracker_is_reported(tmp_path):
    assert tracker.scan_tracker(tmp_path / 'absent.md')[0]['kind'] == 'tracker-missing'

def test_dry_run_never_calls_gh(monkeypatch):

    def forbidden(_args):
        raise AssertionError('dry-run attempted a write')
    monkeypatch.setattr(tracker, '_gh', forbidden)
    result = tracker.propose_issue_stale(123, 'review', 'needs-verification', dry_run=True)
    assert result['issue'] == 123 and '[dry-run]' in result['actions'][0]


# --- tests/test_url_policy_hostname_prefix.py ---

def test_hostname_starting_with_fc_is_not_blocked() -> None:
    for host in ('fcbayern.com', 'fcbarcelona.com', 'fcdallas.net', 'fc', 'fcloud.io'):
        assert host_literal_is_blocked(host) is False, f'{host} ভুলভাবে private ধরা হচ্ছে'

def test_ipv6_unique_local_and_link_local_still_blocked() -> None:
    for host in ('fc00::1', 'fd12:3456::1', 'fe80::1', '[fc00::abcd]'):
        assert host_literal_is_blocked(host) is True, f'{host} এখন ফাঁক দিচ্ছে'

def test_private_ipv4_prefixes_unchanged() -> None:
    for host in ('10.0.0.1', '192.168.1.1', '172.16.0.1', '169.254.1.1'):
        assert host_literal_is_blocked(host) is True


# --- tests/test_user_webhooks_api.py ---

user_webhooks_api__API = '/api/user/webhooks'

@pytest.fixture
def app(monkeypatch):
    from core.config import settings
    monkeypatch.setattr(settings, 'allow_test_auth_bypass', False, raising=False)
    api = FastAPI()
    api.include_router(router)
    return api

def test_outbound_webhooks_require_auth(app):
    assert TestClient(app).get(user_webhooks_api__API).status_code == 401

@pytest.mark.parametrize('method,suffix', [('GET', ''), ('POST', ''), ('DELETE', '/wh_fixture'), ('POST', '/wh_fixture/test')])
def test_outbound_management_and_test_fail_closed(app, monkeypatch, method, suffix):
    outbound = Mock(side_effect=AssertionError('no webhook egress is supported'))
    monkeypatch.setattr(httpx, 'AsyncClient', outbound)
    app.dependency_overrides[get_current_user_token] = lambda: {'sub': 'fixture-user'}
    response = TestClient(app).request(method, user_webhooks_api__API + suffix, json={'url': 'https://example.invalid/fixture'})
    assert response.status_code == 503
    assert 'unavailable' in response.json()['detail']
    outbound.assert_not_called()

def test_outbound_webhooks_are_not_advertised_in_openapi(app):
    assert all((not path.startswith(user_webhooks_api__API) for path in app.openapi()['paths']))


# --- tests/test_verdict_plane_gap_probe.py ---

class TestVerdictPlaneGapProbe(unittest.TestCase):

    def test_self_test(self):
        self.assertEqual(verdict_plane_gap_probe___self_test(), 0)


# --- tests/test_workflow_job_name_guard.py ---

workflow_job_name_guard__REPO_ROOT = Path(__file__).resolve().parents[1]

workflow_job_name_guard__SCRIPT = workflow_job_name_guard__REPO_ROOT / 'ops/ci/workflow_job_name_guard.py'

def test_workflow_job_name_guard_harness_passes():
    result = subprocess.run([sys.executable, str(workflow_job_name_guard__SCRIPT), '--self-test'], cwd=workflow_job_name_guard__REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]

