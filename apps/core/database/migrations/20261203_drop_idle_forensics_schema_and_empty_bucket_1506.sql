-- #1506 (free-tier idle axis): remove two provisioned-but-unused Supabase resources.
--
-- বাংলা মন্তব্য:
-- ১. forensics_20261124 — ২০২৬-১১-২৪-এর onion-incident তদন্তের স্ন্যাপশট (onion_incident_archive,
--    ~৪৭ সারি, browser_credentials/user_keys/sso_sessions/wallets-সহ ৪৭ উৎস-টেবিলের নমুনা)।
--    তদন্ত-ইস্যু #1047/#1193 বন্ধ (2026-12-03); কোনো কোড/খোলা ইস্যু এটি পড়ে না। ৩০-দিনের TTL
--    (fn_drop_expired_forensic_schemas) 2026-12-24-এ এটি এমনিতেই মুছত — owner-এর নির্দেশে আগেই
--    মোছা হলো, কারণ PII/credential স্ন্যাপশট যত কম দিন থাকে তত কম ঝুঁকি। TTL ফাংশন অক্ষত থাকে
--    ভবিষ্যতের forensics_YYYYMMDD স্কিমার জন্য।
-- ২. storage bucket `codebase-dumps` — 2026-07-12-এ তৈরি, কখনো কোনো object নেই, কোনো policy নেই,
--    রিপোতে কোনো রেফারেন্স নেই।
--
-- Safety: প্রতিটি ধাপ নিজে যাচাই করে; প্রত্যাশার বাইরে কিছু পেলে (নতুন টেবিল / object) পুরো
-- migration rollback হয় — চুপচাপ বেশি কিছু মোছে না। Idempotent (আবার চালালে no-op)।

DO $$
DECLARE
  v_tables text[];
BEGIN
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'forensics_20261124') THEN
    SELECT array_agg(c.relname ORDER BY c.relname)
      INTO v_tables
      FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'forensics_20261124'
       AND c.relkind IN ('r', 'p', 'v', 'm', 'f');
    IF v_tables IS NOT NULL AND v_tables <> ARRAY['onion_incident_archive']::text[] THEN
      RAISE EXCEPTION 'forensics_20261124 contains unexpected relations %, refusing to drop', v_tables;
    END IF;
    EXECUTE 'DROP SCHEMA forensics_20261124 CASCADE';
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM storage.buckets WHERE id = 'codebase-dumps') THEN
    IF EXISTS (SELECT 1 FROM storage.objects WHERE bucket_id = 'codebase-dumps') THEN
      RAISE EXCEPTION 'codebase-dumps bucket is not empty, refusing to drop';
    END IF;
    -- storage.protect_delete blocks direct deletes to prevent orphaned objects;
    -- the bucket is verified empty above, so the transaction-local override is safe.
    PERFORM set_config('storage.allow_delete_query', 'true', true);
    DELETE FROM storage.buckets WHERE id = 'codebase-dumps';
  END IF;
END $$;
