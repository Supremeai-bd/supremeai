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

## core/ মডিউল মানচিত্র (প্রাথমিক, ইস্যু #1052 ধাপ ১)

> এটি একটি **প্রাথমিক/living ডকুমেন্ট** — `core/`-এর রুটে থাকা ১৫৬টি `.py` ফাইলের
> মধ্যে যাচাইকৃত সাব-সিস্টেম গ্রুপগুলো এখানে তালিকাভুক্ত করা হলো, নেভিগেশন সহজ করতে।
> পূর্ণাঙ্গ তালিকা নয় — নতুন ফাইল যোগ হলে বা গ্রুপ শনাক্ত হলে এই টেবিল আপডেট করুন।
> প্রকৃত ফাইল স্থানান্তর/রিফ্যাক্টর (ধাপ ২-৫) ইচ্ছাকৃতভাবে **এই ধাপে করা হয়নি** —
> ইস্যু #1052-এর নিজস্ব সতর্কতা অনুযায়ী এটি একটি ঝুঁকিপূর্ণ কাজ এবং P0/P1 শেষ
> হওয়ার পরে আলাদাভাবে করা উচিত।

| সাব-সিস্টেম | ফাইল | নোট |
|---|---|---|
| **কনফিগারেশন** | `config.py`, `config_cache.py`, `config_control_plane.py`, `config_fields.py`, `config_parsers.py`, `config_proxy.py`, `config_registry.py`, `config_validation.py`, `config_validator.py` | ৯টি ফাইল — `core/config/` সাব-প্যাকেজের সবচেয়ে স্পষ্ট প্রার্থী (ধাপ ৩ দেখুন) |
| **ডেটাবেস** | `db.py`, `db_ssl.py` | এর সাথে `database/`, `db_schema_gate.py`-ও সম্পর্কিত |
| **সিকিউরিটি/সিক্রেট** | `secret_utils.py`, `secret_policy.py`, `otp_router.py` | `security/` সাব-প্যাকেজের সাথেও সম্পর্কিত |
| **এজেন্ট** | `agent_factory.py`, `agent_registry.py`, `agent_heartbeat.py`, `agent_tool_policy.py`, `agent_chat_loop.py`, `agent_review_workflow.py`, `agent_mailbox.py` | ৭টি ফাইল — `agents/` সাব-প্যাকেজের সাথেও সম্পর্কিত |
| **মেমরি** | `memory_manager.py` | — |
| **পলিসি** | `effective_policy.py`, `action_policy.py` (রুটে নয়, `core/action_policy.py` দেখুন), `mcp_policy_schema_generated.py` | `effective_policy.py` শুধু `action_policy.py` ইমপোর্ট করে, বাকি পলিসি মডিউল একত্রিত করে না (ইস্যু #1085-এ যাচাই করা হয়েছে) |
| **হেলথ** | `health_routes.py`, `health_policy.py`, `health_check.py` | এর সাথে `health/` সাব-প্যাকেজ (`health_monitor.py`, `self_healer.py`, `proactive_healer.py`) সম্পর্কিত — এগুলো architecturally পৃথক সিস্টেম (ইস্যু #1087-এ যাচাই করা হয়েছে) |
| **ইনটেন্ট/রাউটিং** | `intent_router.py`, `intent_router_v2.py`, `language_router.py` | `intent_router.py`-তে sync `route()` ও async `route_by_intent()` দুটোই ইচ্ছাকৃতভাবে বিদ্যমান — মুছবেন না (ইস্যু #1085-এ যাচাই করা হয়েছে, একবার ভুলবশত মুছে regression হয়েছিল) |
| **ক্যাশ** | `intelligent_cache.py`, `intelligent_cache_bridge.py` | এর সাথে `cache/` সাব-প্যাকেজ (`query_cache.py`, `semantic_cache.py`, `predictive_cache_engine.py`, `autocache_proxy.py`, `multi_layer_cache.py`) সম্পর্কিত — এগুলো architecturally পৃথক, merge করা ঠিক হবে না (ইস্যু #1089-এ যাচাই করা হয়েছে) |
| **ওয়ার্কার/সার্ভিস** | `worker.py`, `worker_service.py`, `service_container.py`, `service_registry.py` | — |
| **কোর ডিসিশন ইঞ্জিন** | `state_machine.py`, `dag_planner.py`, `decision_engine.py`, `context_synthesizer.py` | উপরে "Modules" সেকশনে বিস্তারিত |
| **অ্যাপ এন্ট্রিপয়েন্ট** | `app.py`, `main.py`, `base.py`, `lifespan.py` | — |
| **অন্যান্য** | `constants.py`, `version.py`, `search.py`, `degraded_mode.py`, `cost_guard.py`, `universal_rules.py`, `social_growth.py` | শ্রেণীবিন্যাস প্রয়োজন |

**সম্পর্কিত ইস্যু:** #892 (৬ ইমপোর্ট সাইকেল, ৩০ লেয়ার ভায়োলেশন, ৩৪৫ ডেড-কোড প্রার্থী), #1052 (এই ইস্যু — ধাপ ২-৫ ভবিষ্যতে)