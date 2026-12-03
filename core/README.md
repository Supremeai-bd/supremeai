# SupremeAI Core — Proprietary Decision Moat

Deterministic task DAG planner, agent finite state machine (FSM), role arbiter, and context budget synthesizer.

## Architecture

```text
┌────────────────────────────────────────────────────────┐
│                   SUPREMEAI-CORE                       │
│                                                        │
│   ├── state_machine.py       (Deterministic Agent FSM) │
│   ├── dag_planner.py         (Acyclic Task Graph)      │
│   ├── decision_engine.py     (Role Arbiter & Scope)    │
│   └── context_synthesizer.py (Token Diet & Budgets)    │
└────────────────────────────────────────────────────────┘
```

## Modules

- **`AgentStateMachine` (`state_machine.py`):** Pure state machine managing transitions across `IDLE`, `PLANNING`, `CLAIMED`, `EXECUTING`, `VERIFYING`, `TERMINATED`, `REJECTED` with an immutable transition audit trail.
- **`DAGPlanner` (`dag_planner.py`):** Task dependency graph resolver. Decomposes high-level missions into atomic subtasks, verifies DAG acyclicity using Kahn's algorithm, and computes parallel execution tiers.
- **`DecisionEngine` (`decision_engine.py`):** Determines role specialization (`Coder`, `Scout`, `Auditor`, `Breaker`) and enforces scope-path and risk-tier governance.
- **`ContextSynthesizer` (`context_synthesizer.py`):** Hierarchical context budgeter enforcing the 3-stage progressive disclosure contract (Discovery < 1000 tokens, Activation < 4000 tokens, Full < 16000 tokens).

## Module map (`core/*.py`, #1052)

`core/` keeps 157 modules flat at its root. This map groups them by subsystem so a
module can be found without scrolling the whole directory. It is enforced by
`tests/ci/test_core_flat_ratchet.py`:

- every root module must be listed here;
- the root count can only **shrink**. Put new code in a sub-package (`core/<subsystem>/`), not at the root.

| Subsystem | Root modules | Sub-packages to prefer for new code |
|---|---|---|
| Configuration & flags | `config.py`, `config_cache.py`, `config_classification.py`, `config_control_plane.py`, `config_fields.py`, `config_parsers.py`, `config_proxy.py`, `config_registry.py`, `config_validation.py`, `config_validator.py`, `constants.py`, `feature_flags.py`, `ld_client.py`, `deployment_fallback_defaults.py`, `logging_config.py` | `core/config/` (data files) |
| App bootstrap & lifecycle | `__init__.py`, `main.py`, `app.py`, `app_builder.py`, `lifespan.py`, `shutdown.py`, `startup_validator.py`, `selfcheck.py`, `factory.py`, `base.py`, `exceptions.py`, `service_container.py`, `service_registry.py`, `bg_tasks.py`, `worker.py`, `worker_service.py`, `in_process_dispatcher.py`, `scheduled_task_sweep.py`, `release_info.py`, `version.py`, `conftest.py` | `core/api/` |
| Database & state | `db.py`, `db_ssl.py`, `db_schema_gate.py`, `neon_repository.py`, `state_store.py`, `schema_exporter.py`, `schema_validator.py`, `presence_registry.py`, `connection_registry.py` | `core/database/` |
| Security, policy & sandboxing | `secret_policy.py`, `secret_utils.py`, `action_policy.py`, `effective_policy.py`, `execution_policy.py`, `task_policy.py`, `health_policy.py`, `mcp_policy.py`, `mcp_policy_schema_generated.py`, `url_policy.py`, `upload_validator.py`, `ip_blocklist_manager.py`, `firebase_auth.py`, `otp_router.py`, `ast_security_scanner.py`, `container_auditor.py`, `microvm_sandbox.py`, `autonoguard_engine.py`, `immune_system.py`, `sentinel_agent.py`, `enum_guard.py`, `admin_god.py`, `universal_rules.py`, `rules_mutator.py` | `core/security/` |
| Agents & orchestration | `agent_chat_loop.py`, `agent_factory.py`, `agent_heartbeat.py`, `agent_mailbox.py`, `agent_registry.py`, `agent_review_workflow.py`, `agent_supervisor.py`, `agent_tool_policy.py`, `agent_tool_specs.py`, `state_machine.py`, `dag_planner.py`, `decision_engine.py`, `task_contract.py`, `task_router.py`, `tool_loop.py`, `skill_manager.py`, `multi_platform_orchestrator.py`, `kaggle_orchestrator.py`, `swarm_pubsub.py` | `core/agents/` |
| MCP, tools & capabilities | `mcp_allowlist.py`, `mcp_audit.py`, `mcp_client.py`, `tower_tool_response.py`, `capability_activation.py`, `capability_discovery.py`, `capability_gateway.py`, `execution_adapters.py`, `integration_layer.py`, `marketplace_registry_sync.py`, `target_registry.py` | `core/tools/` |
| Browser & web sessions | `browser_compat_store.py`, `browser_session_catalog.py`, `browser_session_manager.py`, `browser_session_vault.py`, `playwright_manager.py`, `web_ai_session_bridge.py`, `human_behavior.py`, `http_client.py` | `core/tools/browser/` |
| Intent, prompting & LLM I/O | `intent.py`, `intent_router.py`, `intent_router_v2.py`, `language_router.py`, `prompt_enhancement_engine.py`, `prompt_handler.py`, `advanced_reasoning.py`, `context_synthesizer.py`, `output_validator.py`, `factual_verifier.py`, `generation_monitor.py` | `core/llm/` |
| Rate limits, retries & cost | `provider_rate_limiter.py`, `rate_limit.py`, `rate_limit_quota.py`, `retry_budget.py`, `retry_handler.py`, `cost_guard.py` | — |
| Memory, knowledge & search | `memory_manager.py`, `unified_memory.py`, `knowledge_base.py`, `knowledge_contract.py`, `knowledge_facade.py`, `embeddings.py`, `search.py`, `code_indexer.py`, `markdown_indexer.py`, `intelligent_cache.py`, `intelligent_cache_bridge.py`, `user_profiler.py` | `core/memory/` |
| Health, observability & reliability | `health_check.py`, `health_routes.py`, `_monitoring_legacy.py`, `reliability_controller.py`, `degraded_mode.py`, `failure_fingerprint.py`, `intelligent_silent_catcher.py`, `request_context.py`, `self_benchmark.py`, `performance_enhancer.py`, `adaptive_optimizer.py`, `maintenance_pipeline.py`, `type_sync_bus.py` | `core/monitoring/`, `core/health/` |
| Self-improvement & product features | `evolution_module.py`, `feedback_loop.py`, `social_growth.py`, `competitive_kit.py`, `natural_file_presenter.py`, `repo_manager.py`, `code_validator.py`, `analyze_coverage.py` | `core/self_evolution/` |
