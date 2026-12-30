"""Consolidated module-relocation alias tests (shrink Batch 2).

Mechanical merge of tests/ops/test_*_relocation*.py: every original
test body/assertion preserved; colliding test names suffixed per domain.
"""

from __future__ import annotations
import importlib
from pathlib import Path
import pytest
import pickle
from fastapi import FastAPI
from fastapi.testclient import TestClient
from core import exceptions as legacy_errors
from core import request_context as legacy_context
from core.errors import domain_exceptions
from core.monitoring import http_request_context as request_context
import os
import ssl
from types import SimpleNamespace
import hashlib
import subprocess
import sys
from core.errors import fingerprint
from core import failure_fingerprint as legacy
from unittest.mock import MagicMock
from core import release_info
from core.deployment import release_identity


# --- tests/ops/test_agent_mailbox_sentinel_relocation.py ---

ROOT = Path(__file__).resolve().parents[2]

RELOCATIONS = {
    "core.agent_mailbox": "core.agents.runtime.agent_mailbox",
    "core.sentinel_agent": "core.agents.runtime.sentinel_agent",
}

PUBLIC_SYMBOLS = {
    "core.agents.runtime.agent_mailbox": ("AgentMailbox", "get_agent_mailbox", "MailboxMessage"),
    "core.agents.runtime.sentinel_agent": ("SentinelAgent", "sentinel"),
}

@pytest.mark.parametrize("legacy,canonical", list(RELOCATIONS.items()))
def test_legacy_path_is_the_same_module_object(legacy, canonical):
    legacy_mod = importlib.import_module(legacy)
    canonical_mod = importlib.import_module(canonical)
    assert legacy_mod is canonical_mod
    assert Path(canonical_mod.__file__).resolve().is_relative_to(ROOT / "apps/core/agents/runtime")

@pytest.mark.parametrize("module_name", list(PUBLIC_SYMBOLS))
def test_public_symbols_survive_relocation(module_name):
    mod = importlib.import_module(module_name)
    for symbol in PUBLIC_SYMBOLS[module_name]:
        assert hasattr(mod, symbol), f"{module_name}.{symbol} lost"

def test_sentinel_instance_identity_is_preserved():
    legacy = importlib.import_module("core.sentinel_agent")
    canonical = importlib.import_module("core.agents.runtime.sentinel_agent")
    assert legacy.sentinel is canonical.sentinel

# --- tests/ops/test_agent_orchestration_relocation.py ---

_agent_orchestration__RELOCATIONS = {
    "core.agent_supervisor": "core.agents.runtime.agent_supervisor",
}

_agent_orchestration__PUBLIC_SYMBOLS = {
    "core.agents.runtime.agent_supervisor": ("AgentSupervisor", "agent_supervisor"),
}

@pytest.mark.parametrize("legacy,canonical", list(_agent_orchestration__RELOCATIONS.items()))
def test_legacy_path_is_the_same_module_object__agent_orchestration(legacy, canonical):
    legacy_mod = importlib.import_module(legacy)
    canonical_mod = importlib.import_module(canonical)
    assert legacy_mod is canonical_mod
    assert Path(canonical_mod.__file__).resolve().is_relative_to(ROOT / "apps/core/agents/runtime")

@pytest.mark.parametrize("module_name", list(_agent_orchestration__PUBLIC_SYMBOLS))
def test_public_symbols_survive_relocation__agent_orchestration(module_name):
    mod = importlib.import_module(module_name)
    for symbol in _agent_orchestration__PUBLIC_SYMBOLS[module_name]:
        assert hasattr(mod, symbol), f"{module_name}.{symbol} lost"

def test_supervisor_singleton_is_shared_across_paths():
    legacy = importlib.import_module("core.agent_supervisor")
    canonical = importlib.import_module("core.agents.runtime.agent_supervisor")
    assert legacy.agent_supervisor is canonical.agent_supervisor

# --- tests/ops/test_agent_tool_loop_relocation.py ---

_agent_tool_loop__RELOCATIONS = {
    "core.agent_chat_loop": "core.agents.runtime.agent_chat_loop",
    "core.agent_tool_policy": "core.agents.runtime.agent_tool_policy",
}

_agent_tool_loop__PUBLIC_SYMBOLS = {
    "core.agents.runtime.agent_chat_loop": (
        "AgentChatLoop",
        "DEFAULT_MAX_STEPS",
        "HARD_MAX_STEPS",
    ),
    "core.agents.runtime.agent_tool_policy": ("tenant_tool_view",),
}

@pytest.mark.parametrize("legacy,canonical", list(_agent_tool_loop__RELOCATIONS.items()))
def test_legacy_path_is_the_same_module_object__agent_tool_loop(legacy, canonical):
    legacy_mod = importlib.import_module(legacy)
    canonical_mod = importlib.import_module(canonical)
    assert legacy_mod is canonical_mod
    assert Path(canonical_mod.__file__).resolve().is_relative_to(ROOT / "apps/core/agents/runtime")

@pytest.mark.parametrize("module_name", list(_agent_tool_loop__PUBLIC_SYMBOLS))
def test_public_symbols_survive_relocation__agent_tool_loop(module_name):
    mod = importlib.import_module(module_name)
    for symbol in _agent_tool_loop__PUBLIC_SYMBOLS[module_name]:
        assert hasattr(mod, symbol), f"{module_name}.{symbol} lost"

def test_chat_loop_uses_canonical_policy_module():
    loop = importlib.import_module("core.agents.runtime.agent_chat_loop")
    policy = importlib.import_module("core.agents.runtime.agent_tool_policy")
    assert loop.tenant_tool_view is policy.tenant_tool_view

# --- tests/ops/test_agent_tool_specs_relocation.py ---

LEGACY = "core.agent_tool_specs"

CANONICAL = "core.agents.runtime.agent_tool_specs"

def test_legacy_path_is_the_same_module_object__agent_tool_specs():
    legacy = importlib.import_module(LEGACY)
    canonical = importlib.import_module(CANONICAL)
    assert legacy is canonical
    assert Path(canonical.__file__).resolve().is_relative_to(ROOT / "apps/core/agents/runtime")

def test_public_contract_survives_relocation():
    mod = importlib.import_module(CANONICAL)
    for symbol in ("TOOL_SPECS", "SPECS_BY_NAME", "openai_tool_entry"):
        assert hasattr(mod, symbol), f"{symbol} lost"

def test_policy_and_route_share_canonical_specs():
    from core.agents.runtime import agent_tool_policy
    from core.api.routes import agent_tools

    canonical = importlib.import_module(CANONICAL)
    assert agent_tool_policy.TOOL_SPECS is canonical.TOOL_SPECS
    assert agent_tool_policy.openai_tool_entry is canonical.openai_tool_entry
    assert agent_tools.SPECS_BY_NAME is canonical.SPECS_BY_NAME

# --- tests/ops/test_agents_runtime_relocation.py ---

_agents_runtime__RELOCATIONS = {
    "core.agent_factory": "core.agents.runtime.agent_factory",
    "core.agent_heartbeat": "core.agents.runtime.agent_heartbeat",
    "core.agent_registry": "core.agents.runtime.agent_registry",
    "core.agent_review_workflow": "core.agents.runtime.agent_review_workflow",
}

_agents_runtime__PUBLIC_SYMBOLS = {
    "core.agents.runtime.agent_factory": ("DynamicAgentFactory",),
    "core.agents.runtime.agent_heartbeat": (
        "redis_configured_for_heartbeat",
        "run_agent_heartbeat_loop",
    ),
    "core.agents.runtime.agent_registry": ("AgentRecord", "AgentRegistry", "get_agent_registry"),
    "core.agents.runtime.agent_review_workflow": (
        "AgentReviewWorkflow",
        "run_agent_review_workflow",
    ),
}

@pytest.mark.parametrize("legacy,canonical", list(_agents_runtime__RELOCATIONS.items()))
def test_legacy_path_is_the_same_module_object__agents_runtime(legacy, canonical):
    if legacy == "core.agent_factory":
        pytest.importorskip("sqlalchemy")
    legacy_mod = importlib.import_module(legacy)
    canonical_mod = importlib.import_module(canonical)
    assert legacy_mod is canonical_mod
    assert Path(canonical_mod.__file__).resolve().is_relative_to(ROOT / "apps/core/agents/runtime")

@pytest.mark.parametrize("module_name", list(_agents_runtime__PUBLIC_SYMBOLS))
def test_public_symbols_survive_relocation__agents_runtime(module_name):
    if module_name.endswith("agent_factory"):
        pytest.importorskip("sqlalchemy")
    mod = importlib.import_module(module_name)
    for symbol in _agents_runtime__PUBLIC_SYMBOLS[module_name]:
        assert hasattr(mod, symbol), f"{module_name}.{symbol} lost"

def test_registry_default_path_points_at_canonical_yaml():
    mod = importlib.import_module("core.agents.runtime.agent_registry")
    assert Path(mod.DEFAULT_REGISTRY_PATH).resolve() == (ROOT / "apps/core/config/agent_roles.yaml").resolve()
    assert Path(mod.DEFAULT_REGISTRY_PATH).is_file()

def test_review_workflow_is_orchestration_implementation():
    runtime = importlib.import_module("core.agents.runtime.agent_review_workflow")
    canonical = importlib.import_module("core.orchestration.trio_pipeline")
    assert runtime.AgentReviewWorkflow is canonical.AgentReviewWorkflow

# --- tests/ops/test_browser_domain_relocation.py ---

@pytest.mark.parametrize(('legacy', 'canonical'), [
    ('browser_compat_store', 'compat_store'),
    ('browser_session_catalog', 'session_catalog'),
    ('browser_session_manager', 'session_manager'),
    ('browser_session_vault', 'session_vault'),
])
def test_legacy_path_is_same_live_module(legacy, canonical):
    old = importlib.import_module('core.' + legacy)
    new = importlib.import_module('core.tools.browser.' + canonical)
    assert old is new

def test_owner_and_tenant_isolation_and_legacy_pickle():
    old = importlib.import_module('core.browser_session_catalog')
    new = importlib.import_module('core.tools.browser.session_catalog')
    catalog = old.BrowserSessionCatalog()
    saved = old.SavedBrowserSession(tenant_id='t1', owner_id='a', label='safe', url='https://example.com')
    catalog.save(saved)
    assert catalog.list('t1', 'b') == []
    assert catalog.list('t2', 'a') == []
    assert catalog.revoke(saved.id, 't2', 'a') is False
    assert catalog.revoke(saved.id, 't1', 'b') is False
    assert catalog.list('t1', 'a') == [saved]
    # A pickle carrying the old class global remains loadable.
    assert pickle.loads(b'ccore.browser_session_catalog\nSavedBrowserSession\n.') is new.SavedBrowserSession

# --- tests/ops/test_core_domain_relocations.py ---

def test_exception_aliases_and_legacy_pickle_reference():
    names = ('SupremeAIException', 'SupremeAIError', 'AuthenticationError',
             'AuthorizationError', 'ResourceNotFoundError', 'ValidationError',
             'ExecutionError', 'RateLimitError', 'ThirdPartyServiceError',
             'ProviderExhaustedError', 'LLMProviderError', 'QuotaExceededError')
    for name in names:
        assert getattr(legacy_errors, name) is getattr(domain_exceptions, name)
    assert legacy_errors.SupremeAIError is domain_exceptions.SupremeAIException
    assert pickle.loads(b'ccore.exceptions\nAuthenticationError\n.') is domain_exceptions.AuthenticationError
    exc = legacy_errors.ValidationError(details={'field': 'name'})
    assert exc.to_dict()['error'] == {'code': 'VALIDATION_ERROR', 'message': 'Invalid input payload', 'details': {'field': 'name'}}

def test_old_and_new_context_share_single_contextvar():
    assert legacy_context.correlation_id_var is request_context.correlation_id_var
    assert legacy_context.RequestContextMiddleware is request_context.RequestContextMiddleware
    token = legacy_context.correlation_id_var.set('same-context')
    try:
        assert request_context.get_correlation_id() == 'same-context'
    finally:
        request_context.correlation_id_var.reset(token)

def test_http_request_propagates_and_resets_context():
    app = FastAPI()
    app.add_middleware(legacy_context.RequestContextMiddleware)

    @app.get('/context')
    def context():
        return {'old': legacy_context.get_correlation_id(), 'new': request_context.get_correlation_id()}

    response = TestClient(app).get('/context', headers={'X-Request-ID': 'request-123'})
    assert response.status_code == 200
    assert response.headers['X-Correlation-ID'] == 'request-123'
    assert response.json() == {'old': 'request-123', 'new': 'request-123'}
    assert legacy_context.get_correlation_id() == ''

# --- tests/ops/test_core_knowledge_policy_relocation.py ---

_core_knowledge_policy__RELOCATIONS = {
    "core.knowledge_base": ("core.knowledge.memory_vault", "apps/core/knowledge"),
    "core.knowledge_contract": ("core.knowledge.contract", "apps/core/knowledge"),
    "core.knowledge_facade": ("core.knowledge.facade", "apps/core/knowledge"),
    "core.action_policy": ("core.policy.action_policy", "apps/core/policy"),
    "core.execution_policy": ("core.policy.execution_policy", "apps/core/policy"),
    "core.effective_policy": ("core.policy.effective_policy", "apps/core/policy"),
    "core.task_policy": ("core.policy.task_policy", "apps/core/policy"),
}

_core_knowledge_policy__PUBLIC_SYMBOLS = {
    "core.knowledge.memory_vault": ("get_from_memory", "save_to_memory", "MEMORY_FILE_PATH"),
    "core.knowledge.contract": ("KnowledgeRequest", "KnowledgeContractError", "request_from_user"),
    "core.knowledge.facade": ("KnowledgeFacade", "ask_legacy"),
    "core.policy.action_policy": ("ActionMode", "ActionDefinition", "get_action_definition"),
    "core.policy.execution_policy": ("RoutingExecutionMode", "TaskClass", "ProviderBudget"),
    "core.policy.effective_policy": ("EffectivePolicy", "policy_store", "get_effective_policy"),
    "core.policy.task_policy": ("TaskPolicyDecision", "evaluate_goal"),
}

@pytest.mark.parametrize("legacy,canonical_pkg", [(k, v[0]) for k, v in _core_knowledge_policy__RELOCATIONS.items()])
def test_legacy_path_is_the_same_module_object__core_knowledge_policy(legacy, canonical_pkg):
    canonical, expected_dir = _core_knowledge_policy__RELOCATIONS[legacy]
    legacy_mod = importlib.import_module(legacy)
    canonical_mod = importlib.import_module(canonical)
    assert legacy_mod is canonical_mod
    assert Path(canonical_mod.__file__).resolve().is_relative_to(ROOT / expected_dir)

@pytest.mark.parametrize("module_name", list(_core_knowledge_policy__PUBLIC_SYMBOLS))
def test_public_symbols_survive_relocation__core_knowledge_policy(module_name):
    mod = importlib.import_module(module_name)
    for symbol in _core_knowledge_policy__PUBLIC_SYMBOLS[module_name]:
        assert hasattr(mod, symbol), f"{module_name}.{symbol} lost"

def test_memory_vault_roundtrip_through_legacy_path(tmp_path, monkeypatch):
    canonical = importlib.import_module("core.knowledge.memory_vault")
    legacy = importlib.import_module("core.knowledge_base")
    vault = tmp_path / "memory_vault.json"
    vault.write_text("{}")
    monkeypatch.setattr(canonical, "MEMORY_FILE_PATH", str(vault))

    legacy.save_to_memory("prompt", "solution", user_id="tenant-a")
    assert canonical.get_from_memory("prompt", user_id="tenant-a") == "solution"

@pytest.mark.parametrize("override", [False, True])
def test_memory_vault_base_dir_stays_repo_root_or_respects_override(tmp_path, override):
    # Import-time configuration must be tested in a fresh process, regardless of
    # the runner's environment, without writing to the real repository or vault.
    import subprocess
    import sys

    env = os.environ.copy()
    env.pop("SUPREMEAI_BASE_DIR", None)
    env.pop("SUPREMEAI_MEMORY_FILE_PATH", None)
    env["SUPREMEAI_DATA_DIR"] = str(tmp_path / "data")
    # বাংলা: monorepo-তে `core.*` import-root হলো apps/ — subprocess-এ PYTHONPATH
    # না দিলে `from core.knowledge...` ModuleNotFoundError হত (আগে নীরব লাল)।
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT), str(ROOT / "apps"), str(ROOT / "apps" / "core")]
        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    )
    expected = tmp_path / "explicit-base" if override else ROOT
    if override:
        env["SUPREMEAI_BASE_DIR"] = str(expected)
    result = subprocess.run(
        [sys.executable, "-c", "from core.knowledge.memory_vault import BASE_DIR; print(BASE_DIR)"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30, check=True,
    )
    assert Path(result.stdout.strip().splitlines()[-1]).resolve() == expected.resolve()

def test_task_policy_keeps_manual_finance_guard():
    policy = importlib.import_module("core.policy.task_policy")
    decision = policy.evaluate_goal("please pay the invoice now")
    assert decision.allowed is False
    assert decision.risk == "manual"
    assert decision.action == "payment"

# --- tests/ops/test_database_domain_relocation.py ---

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
    from ops.ci.bandit_sast_guard import in_scan_targets

    root = Path(__file__).resolve().parents[2]
    old = 'core/db_schema_gate.py'
    new = 'apps/core/database/db_schema_gate.py'
    baseline = json.loads((root / 'ops/ci/bandit_sast_baseline.json').read_text())
    assert in_scan_targets(old) and in_scan_targets(new)
    assert old not in baseline['findings']
    assert baseline['findings'][new] == {'B310': 1}

def test_schema_contract_rejects_invalid_canonical_even_with_legacy_decoy(tmp_path, monkeypatch, capsys):
    """Do not let legacy shim contents masquerade as canonical table registry."""
    import sys
    from ops.ci import schema_contract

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

# --- tests/ops/test_failure_fingerprint_relocation.py ---

def test_legacy_aliases_are_same_functions():
    assert legacy.make_fingerprint is fingerprint.make_fingerprint
    assert legacy._normalize_message is fingerprint._normalize_message

def test_fingerprint_algorithm_regression():
    exc = ValueError('server 10.2.3.4:8080 request 7 token 0xab')
    raw = 'ValueError:unknown:unknown:server <IP> request <N> token <HEX>'
    assert legacy.make_fingerprint(exc) == hashlib.sha256(raw.encode()).hexdigest()
    assert fingerprint.make_fingerprint(exc) == legacy.make_fingerprint(exc)

def test_real_traceback_matches_both_import_paths():
    try:
        raise RuntimeError('timeout 123')
    except RuntimeError as exc:
        assert fingerprint.make_fingerprint(exc) == legacy.make_fingerprint(exc)

def test_subprocess_imports_old_and_new_paths():
    root = Path(__file__).resolve().parents[2]
    code = ('from core.failure_fingerprint import make_fingerprint as old; '
            'from core.errors.fingerprint import make_fingerprint as new; '
            'assert old is new; assert old(ValueError("x")) == new(ValueError("x"))')
    # বাংলা: monorepo-তে `core.*` import-root হলো apps/ — subprocess-এ PYTHONPATH ছাড়া
    # চলত না (repo root-ও `from apps.…`-জাতীয় চেইনের জন্য লাগে)।
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(root), str(root / "apps"), str(root / "apps" / "core")]
        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    )
    subprocess.run([sys.executable, '-c', code], cwd=root, check=True, env=env)

# --- tests/ops/test_knowledge_indexing_relocation.py ---

REPO_ROOT = Path(__file__).resolve().parents[2]

KNOWLEDGE_DIR = REPO_ROOT / "apps" / "core" / "knowledge"

BATCH_1_EXPORTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("code_indexer", ("CodeIndexer", "get_repo_map")),
    ("markdown_indexer", ("MarkdownIndexer",)),
    ("context_synthesizer", ("ContextStage", "BudgetLimits", "ContextSynthesizer")),
    ("unified_memory", ("MEMORY_DISTILL_ENV", "MEMORY_DISTILL_MIN_CONTENT_CHARS", "MEMORY_DISTILL_SYSTEM_PROMPT", "UnifiedMemoryInterface", "distill_content", "unified_memory")),
    ("embeddings", ("EmbeddingEngine", "_PG_DIM", "_STOPWORDS", "embed_for_pgvector", "embed_query", "get_cache_stats", "get_local_encoder", "hash_vectorize", "local_embed", "remote_embed_cf")),
)

@pytest.mark.parametrize("stem,exports", BATCH_1_EXPORTS)
def test_batch_1_alias_resolves_to_canonical_knowledge_module(stem, exports):
    # বাংলা মন্তব্য: legacy import যেন হুবহু একই module object দেয় (monkeypatch সুরক্ষা)।
    shim = importlib.import_module(f"core.{stem}")
    target = importlib.import_module(f"core.knowledge.{stem}")
    assert shim is target
    assert Path(target.__file__).resolve() == (KNOWLEDGE_DIR / f"{stem}.py").resolve()
    missing = [name for name in exports if not hasattr(target, name)]
    assert not missing, f"core.knowledge.{stem} missing exports: {missing}"

def test_context_synthesizer_and_code_indexer_behave_via_both_paths(tmp_path):
    from core.context_synthesizer import ContextStage as LegacyStage
    from core.context_synthesizer import ContextSynthesizer as LegacySynth
    from core.knowledge.code_indexer import CodeIndexer
    from core.knowledge.context_synthesizer import ContextStage, ContextSynthesizer

    assert LegacyStage is ContextStage and LegacySynth is ContextSynthesizer
    oversized = "x" * 5000
    clipped = ContextSynthesizer.fit_context(ContextStage.STAGE1_DISCOVERY, oversized)
    assert "TRUNCATED" in clipped and len(clipped) < len(oversized)

    sample = tmp_path / "demo.py"
    sample.write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    rendered = CodeIndexer(root_dir=str(tmp_path)).render_repo_map(budget_chars=500)
    assert "greet" in rendered

def test_embedding_stopwords_split_preserves_exact_vocabulary():
    from core.knowledge import _embedding_stopwords as sw

    assert isinstance(sw.STOPWORDS, frozenset)
    assert len(sw.STOPWORDS) == 157
    assert {"the", "and", "এবং", "কিভাবে"}.issubset(sw.STOPWORDS)
    assert all(w == w.strip() and " " not in w for w in sw.STOPWORDS)

def test_unified_memory_legacy_store_delegates_to_shared_helper():
    from core.knowledge.unified_memory import UnifiedMemoryInterface

    iface = object.__new__(UnifiedMemoryInterface)
    iface.long_term_memory = MagicMock()
    payload = "alpha-" * 60
    assert iface.store_long_term_memory("s1", "agent", "task", payload, {"k": 1}, "u1") is True
    iface.long_term_memory.store_memory.assert_called_once_with(
        file_path="s1",
        content=payload,
        summary=payload[:200],
        structure="{}",
        session_id="s1",
        agent_type="agent",
        task_type="task",
        metadata={"k": 1},
        user_id="u1",
    )
    iface.long_term_memory.store_memory.side_effect = RuntimeError("db down")
    assert iface.store_long_term_memory("s1", "agent", "task", "hi") is False

# --- tests/ops/test_llm_input_relocation.py ---

@pytest.mark.parametrize(('old', 'new'), [
    ('intent', 'intent_classification'),
    ('language_router', 'language_selection'),
    ('prompt_handler', 'prompt_utils'),
])
def test_legacy_module_is_canonical(old, new):
    assert importlib.import_module('core.' + old) is importlib.import_module('core.llm.' + new)

def test_legacy_class_pickle_reference_and_prompt_monkeypatch(monkeypatch):
    intent = importlib.import_module('core.llm.intent_classification')
    assert pickle.loads(b'ccore.intent\nIntent\n.') is intent.Intent
    old = importlib.import_module('core.prompt_handler')
    new = importlib.import_module('core.llm.prompt_utils')
    marker = object()
    monkeypatch.setattr(old, 'relocation_test_marker', marker, raising=False)
    assert new.relocation_test_marker is marker

# --- tests/ops/test_release_identity_relocation.py ---

def test_facade_preserves_identity_and_process_start():
    assert release_info.build_release_payload is release_identity.build_release_payload
    assert release_info.resolve_commit is release_identity.resolve_commit
    assert release_info.COMMIT_ENV_KEYS == release_identity.COMMIT_ENV_KEYS
    assert release_info._PROCESS_STARTED_AT == release_identity._PROCESS_STARTED_AT
    assert release_info.build_release_payload()['started_at'] == release_identity.build_release_payload()['started_at']

def test_commit_env_precedence_remains_unchanged(monkeypatch):
    for key in release_identity.COMMIT_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('COMMIT_SHA', 'b' * 40)
    monkeypatch.setenv('RENDER_GIT_COMMIT', 'a' * 40)
    assert release_info.resolve_commit() == 'a' * 40
    assert release_identity.resolve_commit() == 'a' * 40

# --- tests/ops/test_routing_capabilities_relocation.py ---

_routing_capabilities__RELOCATIONS = {
    "core.capability_activation": "core.routing.capability_activation",
    "core.capability_discovery": "core.routing.capability_discovery",
    "core.capability_gateway": "core.routing.capability_gateway",
    "core.decision_engine": "core.routing.decision_engine",
}

_routing_capabilities__PUBLIC_SYMBOLS = {
    "core.routing.capability_activation": ("CapabilityActivationStore", "capability_activation_store"),
    "core.routing.capability_discovery": ("discover_capability", "discover_capabilities"),
    "core.routing.capability_gateway": ("register_core_capabilities", "execute_capability", "HEALTH_CAPABILITY"),
    "core.routing.decision_engine": ("AgentRole", "TaskClassification", "DecisionEngine"),
}

@pytest.mark.parametrize("legacy,canonical", list(_routing_capabilities__RELOCATIONS.items()))
def test_legacy_path_is_the_same_module_object__routing_capabilities(legacy, canonical):
    legacy_mod = importlib.import_module(legacy)
    canonical_mod = importlib.import_module(canonical)
    assert legacy_mod is canonical_mod
    assert Path(canonical_mod.__file__).resolve().is_relative_to(ROOT / "apps/core/routing")

@pytest.mark.parametrize("module_name", list(_routing_capabilities__PUBLIC_SYMBOLS))
def test_public_symbols_survive_relocation__routing_capabilities(module_name):
    mod = importlib.import_module(module_name)
    for symbol in _routing_capabilities__PUBLIC_SYMBOLS[module_name]:
        assert hasattr(mod, symbol), f"{module_name}.{symbol} lost"

def test_discovery_uses_canonical_gateway_and_store():
    discovery = importlib.import_module("core.routing.capability_discovery")
    gateway = importlib.import_module("core.routing.capability_gateway")
    activation = importlib.import_module("core.routing.capability_activation")
    assert discovery.register_core_capabilities is gateway.register_core_capabilities
    assert discovery.capability_activation_store is activation.capability_activation_store

# --- tests/ops/test_routing_orchestration_relocation.py ---

_routing_orchestration__REPO_ROOT = Path(__file__).resolve().parents[2]

ROUTING_DIR = _routing_orchestration__REPO_ROOT / "apps" / "core" / "routing"

BATCH_2_EXPORTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("intent_router", ("IntentRouter", "PromptAction", "ACTION_PATTERNS")),
    ("intent_router_v2", ("IntentRouterV2", "PromptAction", "ACTION_PATTERNS", "intent_router_v2")),
    ("ai_routing", ("DEFAULT_ROUTING", "RoutingDecision", "route", "list_tasks")),
    ("dag_planner", ("DAGPlanner", "TaskNode", "CycleDetectedError")),
    ("task_router", ("TaskRouter", "TaskRecord", "ClaimedTask", "get_task_router", "reset_task_router_for_tests")),
    ("multi_platform_orchestrator", ("MultiPlatformOrchestrator", "ActionType", "OrchestrationPlan", "default_orchestrator")),
    ("kaggle_orchestrator", ("KaggleOrchestrator", "KaggleAccount", "KaggleJob", "KaggleTaskType")),
)

@pytest.mark.parametrize("stem,exports", BATCH_2_EXPORTS)
def test_batch_2_alias_resolves_to_canonical_routing_module(stem, exports):
    # বাংলা মন্তব্য: legacy import যেন হুবহু একই module object দেয় (monkeypatch সুরক্ষা)।
    shim = importlib.import_module(f"core.{stem}")
    target = importlib.import_module(f"core.routing.{stem}")
    assert shim is target
    assert Path(target.__file__).resolve() == (ROUTING_DIR / f"{stem}.py").resolve()
    missing = [name for name in exports if not hasattr(target, name)]
    assert not missing, f"core.routing.{stem} missing exports: {missing}"

def test_intent_routers_remain_distinct_and_share_scoring():
    from core.routing.intent_router import IntentRouter
    from core.routing.intent_router_v2 import IntentRouterV2, _is_research_query

    assert IntentRouter is not IntentRouterV2
    assert IntentRouter().route("hello friend").action_type == "chat"
    assert _is_research_query("current situation of dhaka city?")
    assert _is_research_query("dhakaer current situation")
    assert _is_research_query("বাংলাদেশের বর্তমান পরিস্থিতি।")
    assert not _is_research_query("er current situation")
    assert not _is_research_query("0" * 10_000 + "!")

def test_dag_planner_smoke():
    from core.dag_planner import DAGPlanner as LegacyDAG
    from core.routing.dag_planner import DAGPlanner, TaskNode

    assert LegacyDAG is DAGPlanner
    planner = DAGPlanner()
    planner.add_task(TaskNode(task_id="a", title="first", target_repo="core"))
    planner.add_task(TaskNode(task_id="b", title="second", target_repo="core", dependencies={"a"}))
    assert planner.topological_sort() == ["a", "b"]

def test_multi_platform_linear_parser():
    from core.routing.multi_platform_orchestrator import MultiPlatformOrchestrator

    orch = MultiPlatformOrchestrator()
    plan = orch.parse_ai_output("```python filepath=pkg/mod.py\nx = 1\n```\nrun: `pytest -q`\n")
    assert [a.file_path for a in plan.file_actions] == ["pkg/mod.py"]
    assert plan.verification_commands == ["pytest -q"]
    assert orch.parse_ai_output("a." * 20_000).file_actions == []

def test_kaggle_kernel_template_compiles():
    from core.routing._kaggle_kernel_template import KERNEL_TEMPLATE

    compile(KERNEL_TEMPLATE, "<kaggle_kernel_template>", "exec")

# --- tests/ops/test_security_mcp_relocation.py ---

_security_mcp__REPO_ROOT = Path(__file__).resolve().parents[2]

BATCH_3_EXPORTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("api_key_vault", "core.security", ("ApiKeyVault", "get_vault", "resolve_provider_key")),
    (
        "ast_security_scanner",
        "core.security",
        ("ASTSecurityScanner", "ASTSecurityScannerEngine", "ImmuneSystemScanner", "SecuritySandboxError"),
    ),
    ("ip_blocklist_manager", "core.security", ("IPBlocklistManager", "RulesMutator")),
    ("upload_validator", "core.security", ("MAX_UPLOAD_BYTES", "validate_upload")),
    ("mcp_allowlist", "core.mcp_runtime", ("MCPAllowlist", "get_mcp_servers")),
    ("mcp_audit", "core.mcp_runtime", ("MCPAuditEntry", "audit_tool_call", "get_audit_logger")),
    ("mcp_client", "core.mcp_runtime", ("MCPRegistryClient", "ControlTowerClient", "control_tower")),
    ("mcp_policy", "core.mcp_runtime", ("PolicyEngine", "RiskEngine", "TOOL_PROVIDER_ACTION", "evaluate_tool", "get_policy_engine")),
    ("mcp_policy_schema_generated", "core.mcp_runtime", ("PROVIDER_RULES", "SCHEMA_HASH", "SCHEMA_VERSION", "TOOL_PROVIDER_ACTION")),
)

DEFERRED_ROOT_MODULES: tuple[str, ...] = (
    "apps/core/secret_utils.py",
    "apps/core/secret_policy.py",
    "apps/core/url_policy.py",
    "apps/core/firebase_auth.py",
)

@pytest.mark.parametrize("stem,pkg,exports", BATCH_3_EXPORTS)
def test_batch_3_alias_resolves_to_canonical_module(stem, pkg, exports):
    target = importlib.import_module(f"{pkg}.{stem}")
    try:
        shim = importlib.import_module(f"core.{stem}")
    except ModuleNotFoundError:
        # #2567 রি-স্ট্রাকচার: legacy root-level sys.modules shim সরানো হয়েছে
        # (main-এও নেই) — canonical path + exports যাচাই চলতে থাকে।
        shim = None
    if shim is not None:
        assert shim is target
    # #2567: core.* package এখন apps/core/ থেকে আসে (PYTHONPATH=apps/core)।
    expected = _security_mcp__REPO_ROOT.joinpath("apps", *pkg.split("."), f"{stem}.py").resolve()
    assert Path(target.__file__).resolve() == expected
    missing = [name for name in exports if not hasattr(target, name)]
    assert not missing, f"{pkg}.{stem} missing exports: {missing}"

def test_legacy_security_facades_reexport_canonical_classes():
    from core.immune_system import ImmuneSystemScanner as LegacyScanner
    from core.rules_mutator import RulesMutator as LegacyMutator
    from core.security.ast_security_scanner import ImmuneSystemScanner
    from core.security.ip_blocklist_manager import RulesMutator

    assert LegacyScanner is ImmuneSystemScanner
    assert LegacyMutator is RulesMutator

def test_deferred_bootstrap_and_stub_modules_remain_at_core_root():
    # বাংলা মন্তব্য: core.security.__init__-এর eager fastapi/config import-এর কারণে
    # ৩টি stdlib-only primitive এবং ০-caller firebase_auth stub ইচ্ছাকৃতভাবে রুটে রাখা আছে।
    for rel in DEFERRED_ROOT_MODULES:
        assert (_security_mcp__REPO_ROOT / rel).is_file(), rel
    # core/Dockerfile sets WORKDIR=/app to core/; core/mcp/ would shadow PyPI mcp==1.30.0.
    assert not (_security_mcp__REPO_ROOT / "apps" / "core" / "mcp").exists()

def test_mcp_policy_uses_generated_tool_map_and_evaluates():
    from core.mcp_runtime.mcp_policy import TOOL_PROVIDER_ACTION, evaluate_tool
    from core.mcp_runtime.mcp_policy_schema_generated import TOOL_PROVIDER_ACTION as GEN_MAP

    assert TOOL_PROVIDER_ACTION == GEN_MAP
    assert len(TOOL_PROVIDER_ACTION) > 0
    decision, risk = evaluate_tool("read_graph")
    assert (decision, risk) == ("ALLOW", "R0")
    exec_decision, exec_risk = evaluate_tool("execute_python_code")
    assert (exec_decision, exec_risk) == ("REQUIRE_APPROVAL", "R5")
