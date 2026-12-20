-- Control-plane placeholder seed (Refs #1742).
-- বাংলা: প্রতিটা registry key-র জন্য একটা placeholder মান (code default-এর সমান;
-- plans.catalog / ai_models.catalog-এ আসল আকৃতির মান)। production-এর আগে admin
-- PUT /config দিয়ে সব মান নিজে সেট করবেন — তাই ON CONFLICT DO NOTHING: আবার চালালেও
-- (বা নতুন project-এ migrate করলেও) admin-এর মান কখনো overwrite হয় না।
-- Generated from core/services/config_registry.py; pinned by
-- core/tests/services/test_control_plane_seed.py (registry ⇄ seed sync).
-- default None থাকা বাকি legacy key (model_registry, rate_limit_tiers, llm_max_tokens_* …) seed করা হয়নি:
-- call-site-এ আলাদা আলাদা fallback (যেমন 1500 বনাম 2000) বা বড় in-code structure — seed করলে আচরণ বদলাত।

INSERT INTO public.system_config (key, value, category, description, updated_by)
VALUES
  ('runtime.max_concurrency', '5'::jsonb, 'runtime', 'Maximum concurrent runtime tasks', 'seed:20261206'),
  ('runtime.max_prompt_chars', '20000'::jsonb, 'runtime', 'Maximum prompt size in characters', 'seed:20261206'),
  ('runtime.retry_count', '3'::jsonb, 'runtime', 'Retry count for provider calls', 'seed:20261206'),
  ('runtime.timeout_seconds', '60'::jsonb, 'runtime', 'Timeout for provider calls', 'seed:20261206'),
  ('runtime.browser_session_duration_minutes', '30'::jsonb, 'runtime', 'Browser session duration in minutes', 'seed:20261206'),
  ('feature.self_healing', 'false'::jsonb, 'feature', 'Enable self-healing workflows', 'seed:20261206'),
  ('feature.cost_guard', 'true'::jsonb, 'feature', 'Enable cost guardrails', 'seed:20261206'),
  ('feature.chat', 'true'::jsonb, 'feature', 'Enable chat', 'seed:20261206'),
  ('feature.research', 'true'::jsonb, 'feature', 'Enable research', 'seed:20261206'),
  ('feature.scheduled_tasks', 'true'::jsonb, 'feature', 'Enable scheduled tasks', 'seed:20261206'),
  ('feature.browser', 'false'::jsonb, 'feature', 'Enable browser automation', 'seed:20261206'),
  ('feature.billing', 'true'::jsonb, 'feature', 'Enable billing', 'seed:20261206'),
  ('feature.rollout_percentage', '100'::jsonb, 'feature', 'Feature rollout percentage', 'seed:20261206'),
  ('system.maintenance_mode', 'false'::jsonb, 'system', 'Put public services into maintenance mode', 'seed:20261206'),
  ('system.maintenance_message', '""'::jsonb, 'system', 'Maintenance message shown to users', 'seed:20261206'),
  ('system.degraded_message', '"Service is degraded. Some features may be unavailable."'::jsonb, 'system', 'Degraded-mode message', 'seed:20261206'),
  ('system_modes.active', '"normal"'::jsonb, 'system', 'Operational mode: normal | degraded | maintenance | lockdown', 'seed:20261206'),
  -- বাংলা মন্তব্য (#2374 / PR #2398): max_seats = canonical team seat cap
  -- (owner সহ) — CODE_TIER_LIMITS-এর সাথে parity রাখতে প্রতিটি plan-এ যোগ
  -- (test_control_plane_seed.py::test_catalog_seeds_match_code_derived_values)।
  ('plans.catalog', '{"enterprise": {"max_concurrent_sessions": 100, "max_seats": 50, "max_tokens_per_day": 9999999, "name": "Enterprise Tier", "price_usd": 100.0, "requests_per_minute": 999}, "free": {"max_concurrent_sessions": 2, "max_seats": 1, "max_tokens_per_day": 50000, "name": "Free Tier", "price_usd": 0.0, "requests_per_minute": 20}, "pro": {"max_concurrent_sessions": 20, "max_seats": 10, "max_tokens_per_day": 1000000, "name": "Pro Tier", "price_usd": 10.0, "requests_per_minute": 200}, "starter": {"max_concurrent_sessions": 5, "max_seats": 1, "max_tokens_per_day": 200000, "name": "Starter Tier", "price_usd": 5.0, "requests_per_minute": 60}}'::jsonb, 'limits', 'Per-plan overrides {plan: {price_usd, requests_per_minute, ...}} (core/services/plans_ssot.py)', 'seed:20261206'),
  ('ai_models.catalog', '{"default_chat": {"id": "moonshot/kimi-k2", "provider": "moonshot", "tier": "free"}, "default_fast": {"id": "gemini/flash-2.0", "provider": "gemini", "tier": "free"}, "default_reasoning": {"id": "deepseek/deepseek-v3", "provider": "deepseek", "tier": "pro"}}'::jsonb, 'provider', 'Model alias catalog {alias: {id, provider, tier}} (core/services/ai_models_catalog.py)', 'seed:20261206'),
  ('branding.product_name', '"SupremeAI"'::jsonb, 'branding', 'Product name', 'seed:20261206'),
  ('branding.support_url', '""'::jsonb, 'branding', 'Support URL', 'seed:20261206'),
  ('branding.status_page_url', '""'::jsonb, 'branding', 'Status page URL', 'seed:20261206'),
  ('navigation.user', '["chat", "projects", "research", "scheduled_tasks", "profile", "settings"]'::jsonb, 'navigation', 'User navigation items', 'seed:20261206'),
  ('limits.daily_usage', '1000'::jsonb, 'limits', 'Daily usage limit', 'seed:20261206'),
  ('limits.monthly_usage', '10000'::jsonb, 'limits', 'Monthly usage limit', 'seed:20261206'),
  ('provider.default_model_chat', '"moonshot/kimi-k2"'::jsonb, 'provider', 'Default model for chat', 'seed:20261206'),
  ('provider.fallback_order', '["moonshot/kimi-k2", "deepseek/deepseek-v3", "gemini/flash-2.0"]'::jsonb, 'provider', 'Provider fallback order', 'seed:20261206'),
  ('guardian_ai_temperature', '{"temperature": 0.0}'::jsonb, 'llm', 'Guardian AI LLM params', 'seed:20261206'),
  ('daily_learner_max_tokens', '{"max_tokens": 2000, "temperature": 0.3}'::jsonb, 'llm', 'Daily learner LLM params', 'seed:20261206'),
  ('self_improve_max_tokens', '{"max_tokens": 2048, "temperature": 0.2}'::jsonb, 'llm', 'Refactor proposer LLM params', 'seed:20261206'),
  ('swarm_max_tokens', '{"max_tokens": 1024, "temperature": 0.3}'::jsonb, 'llm', 'Swarm coordination LLM params', 'seed:20261206')
ON CONFLICT (key) DO NOTHING;

INSERT INTO public.feature_flags (feature_name, enabled, rollout_percentage, description, updated_by)
SELECT v.feature_name, v.enabled, v.rollout_percentage, v.description, 'seed:20261206'
FROM (VALUES
  ('mem0_enabled', false, 0, 'Integration flag SUPREMEAI_MEM0_ENABLED (placeholder: off)'),
  ('graphiti_enabled', false, 0, 'Integration flag SUPREMEAI_GRAPHITI_ENABLED (placeholder: off)'),
  ('browser_use_enabled', false, 0, 'Integration flag SUPREMEAI_BROWSER_USE_ENABLED (placeholder: off)'),
  ('e2b_enabled', false, 0, 'Integration flag SUPREMEAI_E2B_ENABLED (placeholder: off)'),
  ('openhands_enabled', false, 0, 'Integration flag SUPREMEAI_OPENHANDS_ENABLED (placeholder: off)')
) AS v(feature_name, enabled, rollout_percentage, description)
ON CONFLICT (feature_name) DO NOTHING;
