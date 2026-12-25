-- Keep binding configuration and its audit trail server-only. The public API must not
-- expose or mutate either table through Supabase/PostgREST. service_role retains its
-- existing grants; authenticated users have no documented ownership relation on these tables.
-- The production catalog confirmed both tables exist and are owned by postgres.
BEGIN;

DO $binding_acl$
DECLARE
  binding_table regclass;
BEGIN
  FOREACH binding_table IN ARRAY ARRAY[
    to_regclass('public.binding_audit'),
    to_regclass('public.model_bindings')
  ]
  LOOP
    -- Some fresh environments may not have provisioned these legacy tables yet.
    IF binding_table IS NOT NULL THEN
      EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', binding_table);
      EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', binding_table);
      EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE %s FROM PUBLIC, anon, authenticated', binding_table);
    END IF;
  END LOOP;
END;
$binding_acl$;

COMMIT;
