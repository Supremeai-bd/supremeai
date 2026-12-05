-- Phase 0 (dynamic-system plan): unify the control-plane config schema.
--
-- বাংলা মন্তব্য: প্রোডে (xtvkltzmberxekoamala, 2026-12-04 read-only probe) তিনটা টেবিলের
-- live schema কোডের তিন রকম DDL-এর সাথে মিলত না:
--   * system_config — id/is_active/version/created_at nullable, default নেই; ConfigService
--     `is_active = true` filter করে, তাই NULL is_active row কখনো পড়াই যেত না।
--   * tools_registry — PK `tool_id`, কিন্তু admin route / seed script / skill_recommender
--     `id` + `dependencies` লিখত → প্রতিটা insert PGRST204-এ fail (টেবিলে ০ row)।
--   * feature_flags — `id`/`created_at`/`updated_at` নেই, অথচ admin endpoint সেগুলো লিখত।
-- এই migration live schema-কেই canonical ধরে শুধু additive/backfill পরিবর্তন করে, আর
-- atomic write+audit-এর জন্য দুটো RPC (`config_set`, `config_flag_set`) ও append-only
-- `config_audit` টেবিল যোগ করে।
--
-- Portability: এই ফাইল fresh Control-Plane DB-তেও (২য় account, CONTROL_PLANE_SUPABASE_URL)
-- হুবহু চলবে — প্রতিটা টেবিল CREATE IF NOT EXISTS, প্রতিটা কলাম ADD IF NOT EXISTS।
-- কোনো app-schema টেবিলে (audit_logs ইত্যাদি) নির্ভরতা নেই। Idempotent — বারবার চালানো নিরাপদ।

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ─────────────────────────────────────────────────────────────── system_config
CREATE TABLE IF NOT EXISTS public.system_config (
  key         varchar(255) PRIMARY KEY,
  value       jsonb        NOT NULL,
  description text,
  category    varchar(100) NOT NULL DEFAULT 'general',
  updated_at  timestamptz  NOT NULL DEFAULT now()
);

ALTER TABLE public.system_config ADD COLUMN IF NOT EXISTS id         uuid;
ALTER TABLE public.system_config ADD COLUMN IF NOT EXISTS is_active  boolean;
ALTER TABLE public.system_config ADD COLUMN IF NOT EXISTS version    integer;
ALTER TABLE public.system_config ADD COLUMN IF NOT EXISTS created_at timestamptz;
ALTER TABLE public.system_config ADD COLUMN IF NOT EXISTS updated_by text;

UPDATE public.system_config SET id = gen_random_uuid()            WHERE id IS NULL;
UPDATE public.system_config SET is_active = true                  WHERE is_active IS NULL;
UPDATE public.system_config SET version = 1                       WHERE version IS NULL OR version < 1;
UPDATE public.system_config SET created_at = coalesce(updated_at, now()) WHERE created_at IS NULL;

ALTER TABLE public.system_config ALTER COLUMN id         SET DEFAULT gen_random_uuid();
ALTER TABLE public.system_config ALTER COLUMN id         SET NOT NULL;
ALTER TABLE public.system_config ALTER COLUMN is_active  SET DEFAULT true;
ALTER TABLE public.system_config ALTER COLUMN is_active  SET NOT NULL;
ALTER TABLE public.system_config ALTER COLUMN version    SET DEFAULT 1;
ALTER TABLE public.system_config ALTER COLUMN version    SET NOT NULL;
ALTER TABLE public.system_config ALTER COLUMN created_at SET DEFAULT now();
ALTER TABLE public.system_config ALTER COLUMN created_at SET NOT NULL;
ALTER TABLE public.system_config ALTER COLUMN category   SET DEFAULT 'general';

-- ORM (core/models/system_config.py) `id`-কে identity ধরে — unique হতে হবে।
CREATE UNIQUE INDEX IF NOT EXISTS system_config_id_key ON public.system_config (id);
ALTER TABLE public.system_config ENABLE ROW LEVEL SECURITY;

-- ─────────────────────────────────────────────────────────────── feature_flags
CREATE TABLE IF NOT EXISTS public.feature_flags (
  feature_name       text PRIMARY KEY,
  enabled            boolean DEFAULT false,
  rollout_percentage integer DEFAULT 0 CHECK (rollout_percentage BETWEEN 0 AND 100),
  allowed_users      text[],
  description        text
);
ALTER TABLE public.feature_flags ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE public.feature_flags ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE public.feature_flags ADD COLUMN IF NOT EXISTS updated_by text;
ALTER TABLE public.feature_flags ENABLE ROW LEVEL SECURITY;

-- ─────────────────────────────────────────────────────────────── tools_registry
CREATE TABLE IF NOT EXISTS public.tools_registry (
  tool_id     text PRIMARY KEY,
  name        text NOT NULL,
  description text,
  version     text DEFAULT '1.0.0',
  is_active   boolean DEFAULT true,
  metadata    jsonb DEFAULT '{}'::jsonb,
  created_at  timestamptz DEFAULT now(),
  file_path   text,
  category    text,
  cost_per_call numeric,
  success_rate  numeric,
  avg_latency_ms integer,
  total_calls integer DEFAULT 0,
  input_schema jsonb,
  handler_type text CHECK (handler_type = ANY (ARRAY['http','stdio','webhook'])),
  handler_config jsonb,
  risk_level  text CHECK (risk_level = ANY (ARRAY['R0','R1','R2','R3','R4','R5','R6'])),
  enabled     boolean,
  status      text
);
ALTER TABLE public.tools_registry ADD COLUMN IF NOT EXISTS dependencies text[] NOT NULL DEFAULT '{}';
ALTER TABLE public.tools_registry ADD COLUMN IF NOT EXISTS updated_at   timestamptz NOT NULL DEFAULT now();
ALTER TABLE public.tools_registry ADD COLUMN IF NOT EXISTS updated_by   text;

-- created_at: live-এ `timestamp without time zone` — বাকি সব টেবিলের মতো timestamptz করা
-- হচ্ছে (UTC ধরে)। শুধু তখনই চলে যখন type এখনও পুরনো, তাই idempotent।
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public' AND table_name = 'tools_registry'
      AND column_name = 'created_at' AND data_type = 'timestamp without time zone'
  ) THEN
    ALTER TABLE public.tools_registry
      ALTER COLUMN created_at TYPE timestamptz USING created_at AT TIME ZONE 'UTC';
  END IF;
END $$;

-- `status` = canonical lifecycle; `enabled`/`is_active` legacy mirrors (MCP control plane
-- `enabled !== false && status !== 'disabled'` filter করে)।
UPDATE public.tools_registry SET status = 'active' WHERE status IS NULL;
ALTER TABLE public.tools_registry ALTER COLUMN status SET DEFAULT 'active';
ALTER TABLE public.tools_registry ALTER COLUMN status SET NOT NULL;
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.tools_registry'::regclass AND conname = 'tools_registry_status_check'
  ) THEN
    ALTER TABLE public.tools_registry
      ADD CONSTRAINT tools_registry_status_check
      CHECK (status = ANY (ARRAY['active', 'disabled', 'archived']));
  END IF;
END $$;
ALTER TABLE public.tools_registry ENABLE ROW LEVEL SECURITY;

-- ─────────────────────────────────────────────────────────────── config_audit
-- Append-only change log for every control-plane write (config + flags).
CREATE TABLE IF NOT EXISTS public.config_audit (
  id           bigserial PRIMARY KEY,
  table_name   text        NOT NULL,
  record_key   text        NOT NULL,
  action       text        NOT NULL,
  actor        text        NOT NULL DEFAULT 'system',
  old_value    jsonb,
  new_value    jsonb,
  old_version  integer,
  new_version  integer,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS config_audit_record_idx
  ON public.config_audit (table_name, record_key, created_at DESC);
ALTER TABLE public.config_audit ENABLE ROW LEVEL SECURITY;
REVOKE UPDATE, DELETE, TRUNCATE ON public.config_audit FROM PUBLIC, anon, authenticated;

-- ─────────────────────────────────────────────────────────────── config_set RPC
-- Atomic: row lock → optimistic version check → upsert + version bump → audit row.
CREATE OR REPLACE FUNCTION public.config_set(
  p_key              text,
  p_value            jsonb,
  p_category         text    DEFAULT NULL,
  p_actor            text    DEFAULT 'system',
  p_expected_version integer DEFAULT NULL,
  p_description      text    DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_found       boolean;
  v_old_value   jsonb;
  v_old_version integer;
  v_old_cat     text;
  v_new_version integer;
  v_actor       text := coalesce(nullif(trim(p_actor), ''), 'system');
BEGIN
  IF p_key IS NULL OR length(trim(p_key)) = 0 THEN
    RAISE EXCEPTION 'config key is required' USING ERRCODE = '22023';
  END IF;
  IF p_value IS NULL THEN
    RAISE EXCEPTION 'config value is required (use JSON null explicitly)' USING ERRCODE = '22023';
  END IF;

  SELECT value, version, category INTO v_old_value, v_old_version, v_old_cat
  FROM public.system_config WHERE key = p_key FOR UPDATE;
  v_found := FOUND;

  IF p_expected_version IS NOT NULL
     AND coalesce(v_old_version, 0) <> p_expected_version THEN
    RAISE EXCEPTION 'config version conflict for %: expected %, current %',
      p_key, p_expected_version, coalesce(v_old_version, 0)
      USING ERRCODE = '40001';
  END IF;

  IF v_found THEN
    v_new_version := coalesce(v_old_version, 0) + 1;
    UPDATE public.system_config
       SET value = p_value,
           category = coalesce(p_category, category),
           description = coalesce(p_description, description),
           version = v_new_version,
           is_active = true,
           updated_at = now(),
           updated_by = v_actor
     WHERE key = p_key;
  ELSE
    v_new_version := 1;
    INSERT INTO public.system_config (key, value, category, description, version, is_active, updated_by)
    VALUES (p_key, p_value, coalesce(p_category, 'general'), p_description, 1, true, v_actor);
  END IF;

  INSERT INTO public.config_audit
    (table_name, record_key, action, actor, old_value, new_value, old_version, new_version)
  VALUES
    ('system_config', p_key, CASE WHEN v_found THEN 'update' ELSE 'create' END,
     v_actor, v_old_value, p_value, v_old_version, v_new_version);

  RETURN jsonb_build_object(
    'key', p_key,
    'version', v_new_version,
    'previous_version', v_old_version,
    'created', NOT v_found,
    'category', coalesce(p_category, v_old_cat, 'general')
  );
END;
$$;

-- ─────────────────────────────────────────────────────────────── config_flag_set RPC
CREATE OR REPLACE FUNCTION public.config_flag_set(
  p_name          text,
  p_enabled       boolean DEFAULT NULL,
  p_rollout       integer DEFAULT NULL,
  p_allowed_users text[]  DEFAULT NULL,
  p_description   text    DEFAULT NULL,
  p_actor         text    DEFAULT 'system'
) RETURNS jsonb
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_old   public.feature_flags%ROWTYPE;
  v_new   public.feature_flags%ROWTYPE;
  v_found boolean;
  v_actor text := coalesce(nullif(trim(p_actor), ''), 'system');
BEGIN
  IF p_name IS NULL OR length(trim(p_name)) = 0 THEN
    RAISE EXCEPTION 'feature flag name is required' USING ERRCODE = '22023';
  END IF;
  IF p_rollout IS NOT NULL AND (p_rollout < 0 OR p_rollout > 100) THEN
    RAISE EXCEPTION 'rollout must be between 0 and 100' USING ERRCODE = '22023';
  END IF;

  SELECT * INTO v_old FROM public.feature_flags WHERE feature_name = p_name FOR UPDATE;
  v_found := FOUND;

  IF v_found THEN
    UPDATE public.feature_flags
       SET enabled = coalesce(p_enabled, enabled),
           rollout_percentage = coalesce(p_rollout, rollout_percentage),
           allowed_users = CASE WHEN p_allowed_users IS NULL THEN allowed_users
                                WHEN cardinality(p_allowed_users) = 0 THEN NULL
                                ELSE p_allowed_users END,
           description = coalesce(p_description, description),
           updated_at = now(),
           updated_by = v_actor
     WHERE feature_name = p_name
     RETURNING * INTO v_new;
  ELSE
    INSERT INTO public.feature_flags
      (feature_name, enabled, rollout_percentage, allowed_users, description, updated_by)
    VALUES
      (p_name, coalesce(p_enabled, false), coalesce(p_rollout, 100),
       nullif(p_allowed_users, '{}'::text[]), p_description, v_actor)
    RETURNING * INTO v_new;
  END IF;

  INSERT INTO public.config_audit (table_name, record_key, action, actor, old_value, new_value)
  VALUES ('feature_flags', p_name, CASE WHEN v_found THEN 'update' ELSE 'create' END, v_actor,
          CASE WHEN v_found THEN to_jsonb(v_old) END, to_jsonb(v_new));

  RETURN to_jsonb(v_new);
END;
$$;

-- Writes only through service_role (backend). anon/authenticated কখনো সরাসরি নয়।
REVOKE ALL ON FUNCTION public.config_set(text, jsonb, text, text, integer, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.config_flag_set(text, boolean, integer, text[], text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.config_set(text, jsonb, text, text, integer, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.config_flag_set(text, boolean, integer, text[], text, text) TO service_role;

COMMIT;
