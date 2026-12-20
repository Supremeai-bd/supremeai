-- #1506 (free-tier overuse axis): drop exact-duplicate indexes in public.
--
-- বাংলা মন্তব্য: প্রোডে ১৯টা গ্রুপে একই কলামে ২–৩টা হুবহু একই index ছিল (alembic `ix_*`,
-- পুরনো reconcile/boot DDL `idx_*`, আর UNIQUE/PK constraint-এর নিজের index)। ডুপ্লিকেট index
-- কোনো query দ্রুত করে না, কিন্তু প্রতিটা INSERT/UPDATE-এ বাড়তি লেখা ও জায়গা খায়।
-- ai_memory-তে ৩টা ANN index (২টা ivfflat + ১টা hnsw) ছিল — ai_memory_phase_c.sql নিজেই বলে
-- "two ANN indexes would double write amplification"; canonical = ix_ai_memory_embedding_hnsw।
--
-- নিয়ম: constraint/PK-এর index ও model/alembic-এর canonical নাম রাখা হয়। প্রতিটা drop তখনই হয়
-- যখন রাখার index-টা আছে এবং (ANN বাদে) definition হুবহু এক — না মিললে NOTICE দিয়ে skip।
-- Boot DDL যাতে এগুলো আবার না বানায়: core/startup/api_key_tables.py ও
-- core/database/supabase_client.py একই PR-এ ঠিক করা হয়েছে। Idempotent।

DO $$
DECLARE
  pair record;
  v_drop_def text;
  v_keep_def text;
BEGIN
  FOR pair IN
    SELECT * FROM (VALUES
      ('ai_memory_created_at_idx',               'ix_ai_memory_created_at_desc',        false),
      ('idx_ai_memory_created_at',               'ix_ai_memory_created_at_desc',        false),
      ('idx_ai_memory_session_id',               'ix_ai_memory_session_id',             false),
      ('idx_ai_memory_user_task',                'ix_ai_memory_user_task',              false),
      ('idx_ai_memory_user_id',                  'ix_ai_memory_user_id',                false),
      ('ai_memory_embedding_idx',                'ix_ai_memory_embedding_hnsw',         true),
      ('ix_ai_memory_embedding_ivfflat',         'ix_ai_memory_embedding_hnsw',         true),
      ('idx_api_keys_hash',                      'api_keys_key_hash_key',               false),
      ('idx_api_keys_key_hash',                  'api_keys_key_hash_key',               false),
      ('idx_automation_executions_event_id',     'ix_automation_executions_event_id',   false),
      ('idx_automation_executions_status',       'ix_automation_executions_status',     false),
      ('idx_automation_executions_trace_id',     'ix_automation_executions_trace_id',   false),
      ('idx_automation_executions_workflow_key', 'ix_automation_executions_workflow_key', false),
      ('idx_ci_reports_run_id',                  'ci_reports_run_id_key',               false),
      ('ix_dynamic_agents_id',                   'dynamic_agents_pkey',                 false),
      ('idx_merge_learning_pr',                  'merge_learning_reports_pr_number_key', false),
      ('ix_run_events_run_seq',                  'uq_run_events_run_seq',               false),
      ('ix_runs_idempotency_key',                'uq_runs_idempotency_key',             false),
      ('ix_secret_rotations_name_scope',         'uq_secret_rotations_name_scope',      false),
      ('ix_system_config_key',                   'system_config_pkey',                  false),
      ('idx_tenant_usage_date',                  'tenant_usage_tenant_id_date_key',     false),
      ('idx_users_email',                        'users_email_key',                     false)
    ) AS t(drop_name, keep_name, ann)
  LOOP
    SELECT regexp_replace(indexdef, '^CREATE (UNIQUE )?INDEX \S+ ON ', '')
      INTO v_drop_def FROM pg_indexes WHERE schemaname = 'public' AND indexname = pair.drop_name;
    SELECT regexp_replace(indexdef, '^CREATE (UNIQUE )?INDEX \S+ ON ', '')
      INTO v_keep_def FROM pg_indexes WHERE schemaname = 'public' AND indexname = pair.keep_name;

    IF v_drop_def IS NULL THEN
      CONTINUE;  -- already gone
    ELSIF v_keep_def IS NULL THEN
      RAISE NOTICE 'skip %: keeper % missing', pair.drop_name, pair.keep_name;
    ELSIF NOT pair.ann AND v_drop_def <> v_keep_def THEN
      RAISE NOTICE 'skip %: definition differs from %', pair.drop_name, pair.keep_name;
    ELSE
      EXECUTE format('DROP INDEX public.%I', pair.drop_name);
    END IF;
  END LOOP;
END $$;
