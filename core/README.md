# SupremeAI Core — Proprietary Decision Moat

Deterministic task DAG planner, agent finite state machine (FSM), role arbiter, and context budget synthesizer.

## Architecture

```text
┌────────────────────────────────────────────────────────┐
│                   SUPREMEAI-CORE                       │
│                                                        │
│   ├── orchestration/state_machine.py (Agent FSM)        │
│   ├── dag_planner.py         (Acyclic Task Graph)      │
│   ├── decision_engine.py     (Role Arbiter & Scope)    │
│   └── context_synthesizer.py (Token Diet & Budgets)    │
└────────────────────────────────────────────────────────┘
```

## Modules

- **`AgentStateMachine` (`orchestration/state_machine.py`):** Pure state machine managing transitions across `IDLE`, `PLANNING`, `CLAIMED`, `EXECUTING`, `VERIFYING`, `TERMINATED`, `REJECTED` with an immutable transition audit trail.
- **`DAGPlanner` (`dag_planner.py`):** Task dependency graph resolver. Decomposes high-level missions into atomic subtasks, verifies DAG acyclicity using Kahn's algorithm, and computes parallel execution tiers.
- **`DecisionEngine` (`decision_engine.py`):** Determines role specialization (`Coder`, `Scout`, `Auditor`, `Breaker`) and enforces scope-path and risk-tier governance.
- **`ContextSynthesizer` (`context_synthesizer.py`):** Hierarchical context budgeter enforcing the 3-stage progressive disclosure contract (Discovery < 1000 tokens, Activation < 4000 tokens, Full < 16000 tokens).

## core/ — যাচাইকৃত সতর্কতা (ইস্যু #1052 ধাপ ১, #1421 থেকে)

> নিচের **Module map**-এ `core/`-এর রুটের ১৫১টি `.py` ফাইলের প্রতিটি সাব-সিস্টেম অনুযায়ী আছে

> (`tests/ci/test_core_flat_ratchet.py` দিয়ে বাধ্যতামূলক)। প্রকৃত ফাইল স্থানান্তর/রিফ্যাক্টর (ধাপ ২–৪)
> ইচ্ছাকৃতভাবে করা হয়নি — ইস্যু #1052-এর নিজস্ব সতর্কতা অনুযায়ী এটি ঝুঁকিপূর্ণ এবং আলাদাভাবে করা উচিত।
> মার্জ/মুছে ফেলার আগে এই যাচাইকৃত নোটগুলো পড়ুন:

- **কনফিগারেশন:** `config_*` পরিবার `core/config/` সাব-প্যাকেজের সবচেয়ে স্পষ্ট প্রার্থী — কিন্তু `core/config/` ইতিমধ্যে একটি **ডেটা ডিরেক্টরি** হিসেবে আছে, তাই নামকরণে owner-সিদ্ধান্ত লাগবে।
- **পলিসি:** `effective_policy.py` শুধু `action_policy.py` ইমপোর্ট করে, বাকি পলিসি মডিউল একত্রিত করে না (ইস্যু #1085-এ যাচাইকৃত)।
- **হেলথ:** `health/` সাব-প্যাকেজ (`health_monitor.py`, `self_healer.py`, `proactive_healer.py`) architecturally পৃথক সিস্টেম (ইস্যু #1087-এ যাচাইকৃত)।
- **ইনটেন্ট/রাউটিং:** `intent_router.py`-তে sync `route()` ও async `route_by_intent()` দুটোই ইচ্ছাকৃত — **মুছবেন না** (ইস্যু #1085; একবার ভুলবশত মুছে regression হয়েছিল)।
- **ক্যাশ:** `cache/` সাব-প্যাকেজ (`query_cache.py`, `semantic_cache.py`, `predictive_cache_engine.py`, `multi_layer_cache.py`) architecturally পৃথক — অন্ধভাবে merge নয় (ইস্যু #1089; অব্যবহৃত `autocache_proxy` Rule 12 Hard Cut-এ মুছে ফেলা হয়েছে)।

**সম্পর্কিত ইস্যু:** #892 (৬ ইমপোর্ট সাইকেল, ৩০ লেয়ার ভায়োলেশন, ৩৪৫ ডেড-কোড প্রার্থী), #1052 (ধাপ ২–৪ ভবিষ্যতে)

## Module map (`core/*.py`, #1052)

`core/` keeps 151 modules flat at its root. This map groups them by subsystem so a

module can be found without scrolling the whole directory. It is enforced by
`tests/ci/test_core_flat_ratchet.py`:

- every root module must be listed here;
- the root count can only **shrink**. Put new code in a sub-package (`core/<subsystem>/`), not at the root.

| Subsystem | Root modules | Sub-packages to prefer for new code |
|---|---|---|
| Configuration & flags | `config.py`, `config_classification.py`, `config_specs_data.py`, `config_control_plane.py`, `config_fields.py`, `config_parsers.py`, `config_proxy.py`, `config_registry.py`, `config_validation.py`, `config_validator.py`, `operational_configs.py`, `constants.py`, `feature_flags.py`, `feature_flag_service.py`, `ld_client.py`, `deployment_fallback_defaults.py`, `logging_config.py` | `core/config/` (data files), `core/cache/` (`cache/config_cache.py`) |
| App bootstrap & lifecycle | `__init__.py`, `main.py`, `app.py`, `app_builder.py`, `lifespan.py`, `shutdown.py`, `startup_validator.py`, `selfcheck.py`, `factory.py`, `base.py`, `exceptions.py`, `service_container.py`, `service_registry.py`, `bg_tasks.py`, `worker.py`, `worker_service.py`, `in_process_dispatcher.py`, `scheduled_task_sweep.py`, `release_info.py`, `version.py`, `conftest.py` | `core/api/` |
| Database & state | `db.py`, `db_ssl.py`, `db_schema_gate.py`, `neon_repository.py`, `state_store.py`, `schema_exporter.py`, `schema_validator.py`, `presence_registry.py`, `connection_registry.py` | `core/database/` |
| Security, policy & sandboxing | `secret_policy.py`, `secret_utils.py`, `action_policy.py`, `effective_policy.py`, `execution_policy.py`, `task_policy.py`, `mcp_policy.py`, `mcp_policy_schema_generated.py`, `url_policy.py`, `upload_validator.py`, `ip_blocklist_manager.py`, `firebase_auth.py`, `otp_router.py`, `ast_security_scanner.py`, `container_auditor.py`, `microvm_sandbox.py`, `autonoguard_engine.py`, `immune_system.py`, `sentinel_agent.py`, `enum_guard.py`, `admin_god.py`, `universal_rules.py`, `rules_mutator.py`, `api_key_vault.py`, `web_learning_policy.py` | `core/security/` |
| Agents & orchestration | `agent_chat_loop.py`, `agent_factory.py`, `agent_heartbeat.py`, `agent_mailbox.py`, `agent_registry.py`, `agent_review_workflow.py`, `agent_supervisor.py`, `agent_tool_policy.py`, `agent_tool_specs.py`, `dag_planner.py`, `decision_engine.py`, `task_contract.py`, `task_router.py`, `tool_loop.py`, `skill_manager.py`, `multi_platform_orchestrator.py`, `kaggle_orchestrator.py`, `swarm_pubsub.py` | `core/agents/` |
| MCP, tools & capabilities | `mcp_allowlist.py`, `mcp_audit.py`, `mcp_client.py`, `tower_tool_response.py`, `capability_activation.py`, `capability_discovery.py`, `capability_gateway.py`, `execution_adapters.py`, `integration_layer.py`, `marketplace_registry_sync.py`, `target_registry.py` | `core/tools/` |
| Browser & web sessions | `browser_compat_store.py`, `browser_session_catalog.py`, `browser_session_manager.py`, `browser_session_vault.py`, `playwright_manager.py`, `web_ai_session_bridge.py`, `human_behavior.py`, `http_client.py` | `core/tools/browser/` |
| Intent, prompting & LLM I/O | `intent.py`, `intent_router.py`, `intent_router_v2.py`, `ai_routing.py`, `language_router.py`, `prompt_enhancement_engine.py`, `prompt_handler.py`, `advanced_reasoning.py`, `context_synthesizer.py`, `output_validator.py`, `factual_verifier.py`, `generation_monitor.py` | `core/llm/` |
| Rate limits, retries & cost | `provider_rate_limiter.py`, `rate_limit.py`, `resilience/retry_budget.py`, `resilience/retry_handler.py`, `cost_guard.py` | `core/limits/` (`limits/rate_limit_quota.py`) |
| Memory, knowledge & search | `memory_manager.py`, `unified_memory.py`, `knowledge_base.py`, `knowledge_contract.py`, `knowledge_facade.py`, `embeddings.py`, `search.py`, `code_indexer.py`, `markdown_indexer.py`, `user_profiler.py` | `core/memory/`, `core/cache/` (`cache/intelligent_cache*.py`) |

| Health, observability & reliability | `health_check.py`, `_monitoring_legacy.py`, `resilience/reliability_controller.py`, `degraded_mode.py`, `failure_fingerprint.py`, `intelligent_silent_catcher.py`, `request_context.py`, `self_benchmark.py`, `performance_enhancer.py`, `adaptive_optimizer.py`, `maintenance_pipeline.py` | `core/monitoring/`, `core/health/` (`health/health_policy.py`), `core/api/routes/` (`api/routes/health_routes.py`) |
| Self-improvement & product features | `evolution_module.py`, `feedback_loop.py`, `social_growth.py`, `natural_file_presenter.py`, `repo_manager.py`, `code_validator.py`, `analyze_coverage.py` | `core/self_evolution/` |
