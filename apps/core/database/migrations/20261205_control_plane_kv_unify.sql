-- Control-plane KV unification (blueprint v2 §3.1, owner decision #1).
--
-- বাংলা মন্তব্য: Phase 0 (#1697) Python-এর `system_config` (singular) শক্ত করেছিল, আর #1695
-- TS MCP control plane-এর জন্য আলাদা `system_configs` (plural, config_key/config_value)
-- টেবিল বানিয়েছিল — একই কাজের দুটো KV টেবিল (user point 3 "one generic table" ভঙ্গ)।
-- সমাধান:
--   1. `system_config` = একমাত্র canonical KV টেবিল।
--   2. `system_configs` = তার উপর auto-updatable compatibility VIEW — #1695-এর TS কোড
--      (select / upsert on_conflict=config_key) কোনো পরিবর্তন ছাড়াই চলে, কিন্তু সব লেখা
--      এক টেবিলে পড়ে।
--   3. version bump + config_audit + pg_notify এখন TRIGGER-এ — RPC, view, ORM বা সরাসরি SQL,
--      যে পথেই লেখা হোক একই নিয়ম (আগে শুধু config_set RPC audit করত)।
-- `system_configs` টেবিলে row থাকলে আগে `system_config`-এ কপি হয়, তারপর drop।
-- Idempotent, portable (শুধু system_config + config_audit-এর উপর নির্ভর করে, যেগুলো
-- 20261204_control_plane_config_phase0.sql বানায় — সেটা আগে চালাতে হবে)।

BEGIN;

-- ─────────────────────────────────────────── 1. versioning trigger (BEFORE)
CREATE OR REPLACE FUNCTION public.system_config_versioning()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
  IF TG_OP = 'UPDATE' THEN
    -- writer নিজে version না বাড়ালে (view/ORM/direct SQL) এখানে বাড়ে; config_set RPC
    -- explicitly version+1 সেট করে, তাই double bump হয় না।
    IF NEW.version IS NOT DISTINCT FROM OLD.version THEN
      NEW.version := coalesce(OLD.version, 0) + 1;
    END IF;
    NEW.id := OLD.id;
    NEW.created_at := OLD.created_at;
    NEW.updated_at := now();
  ELSE
    NEW.version := coalesce(NEW.version, 1);
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS system_config_versioning ON public.system_config;
CREATE TRIGGER system_config_versioning
  BEFORE INSERT OR UPDATE ON public.system_config
  FOR EACH ROW EXECUTE FUNCTION public.system_config_versioning();

-- ─────────────────────────────────────────── 2. audit + notify trigger (AFTER)
CREATE OR REPLACE FUNCTION public.system_config_audit()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
DECLARE
  v_key text := CASE WHEN TG_OP = 'DELETE' THEN OLD.key ELSE NEW.key END;
BEGIN
  INSERT INTO public.config_audit
    (table_name, record_key, action, actor, old_value, new_value, old_version, new_version)
  VALUES (
    'system_config',
    v_key,
    CASE TG_OP WHEN 'INSERT' THEN 'create' WHEN 'UPDATE' THEN 'update' ELSE 'delete' END,
    coalesce(
      nullif(trim(CASE WHEN TG_OP = 'DELETE' THEN OLD.updated_by ELSE NEW.updated_by END), ''),
      current_user::text
    ),
    CASE WHEN TG_OP <> 'INSERT' THEN OLD.value END,
    CASE WHEN TG_OP <> 'DELETE' THEN NEW.value END,
    CASE WHEN TG_OP <> 'INSERT' THEN OLD.version END,
    CASE WHEN TG_OP <> 'DELETE' THEN NEW.version END
  );
  -- Cross-process invalidation hook (Phase 3 subscriber): payload = key only, never values.
  PERFORM pg_notify('config_changed', 'system_config:' || v_key);
  RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS system_config_audit ON public.system_config;
CREATE TRIGGER system_config_audit
  AFTER INSERT OR UPDATE OR DELETE ON public.system_config
  FOR EACH ROW EXECUTE FUNCTION public.system_config_audit();

-- ─────────────────────────────────────────── 3. config_set RPC (audit moved to trigger)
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

  SELECT version, category INTO v_old_version, v_old_cat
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
           updated_by = v_actor
     WHERE key = p_key;
  ELSE
    v_new_version := 1;
    INSERT INTO public.system_config (key, value, category, description, version, is_active, updated_by)
    VALUES (p_key, p_value, coalesce(p_category, 'general'), p_description, 1, true, v_actor);
  END IF;
  -- config_audit row + pg_notify: system_config_audit trigger (একই transaction)।

  RETURN jsonb_build_object(
    'key', p_key,
    'version', v_new_version,
    'previous_version', v_old_version,
    'created', NOT v_found,
    'category', coalesce(p_category, v_old_cat, 'general')
  );
END;
$$;
REVOKE ALL ON FUNCTION public.config_set(text, jsonb, text, text, integer, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.config_set(text, jsonb, text, text, integer, text) TO service_role;

-- ─────────────────────────────────────────── 4. system_configs → compatibility view
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relname = 'system_configs' AND c.relkind = 'r'
  ) THEN
    INSERT INTO public.system_config (key, value, description, updated_by, category)
    SELECT config_key, coalesce(config_value, '{}'::jsonb), description, updated_by, 'control_plane'
    FROM public.system_configs
    ON CONFLICT (key) DO NOTHING;
    -- legacy table retired after the copy above
    DROP TABLE public.system_configs;
  END IF;
END $$;

-- Plain column references only → PostgreSQL auto-updatable (INSERT/UPDATE/DELETE and
-- INSERT … ON CONFLICT (config_key) DO UPDATE work, which is what PostgREST upsert sends).
CREATE OR REPLACE VIEW public.system_configs
WITH (security_invoker = true) AS
SELECT key          AS config_key,
       value        AS config_value,
       description,
       updated_by,
       created_at,
       updated_at
FROM public.system_config;

ALTER VIEW public.system_configs ALTER COLUMN config_value SET DEFAULT '{}'::jsonb;
COMMENT ON VIEW public.system_configs IS
  'Compatibility view over system_config (canonical KV). Writes land in system_config and are versioned + audited by trigger.';

REVOKE ALL ON public.system_configs FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.system_configs TO service_role;

COMMIT;

-- PostgREST: table → view swap needs a schema-cache reload.
NOTIFY pgrst, 'reload schema';
