-- ═══════════════════════════════════════════════════════════════════════════
-- Forensic schema retention (Issue #1193 / #1047, cross-repo synced)
-- ═══════════════════════════════════════════════════════════════════════════
-- বাংলা: ঘটনা-তদন্তের সময় `forensics_YYYYMMDD` নামে স্কিমা তৈরি হয় (দেখুন
-- forensics_20261124.onion_incident_archive) — কিন্তু তদন্ত শেষ হওয়ার পরে কোনো
-- স্বয়ংক্রিয় পরিষ্কার-ব্যবস্থা ছিল না। এই স্কিমাগুলোতে প্রায়ই PII/token স্ন্যাপশট
-- থাকে (এই নির্দিষ্ট ঘটনায়: browser_credentials, user_keys, sso_sessions,
-- user_wallets, credit_wallets সহ ৪৭টি উৎস-টেবিল থেকে ১টি করে সারি) — রিটেনশন
-- নীতি ছাড়া অনির্দিষ্টকাল বসে থাকা একটি কমপ্লায়েন্স ঝুঁকি।
--
-- এই ফাংশন TTL-এর চেয়ে পুরনো `forensics_*` স্কিমাগুলো খুঁজে ড্রপ করে।
-- RPC-first প্যাটার্ন (core/ai_memory/retention.py-এর fn_ai_memory_retention_cleanup
-- কনভেনশন অনুসরণ করে): SECURITY DEFINER, service_role-মালিকানাধীন, শুধু
-- মেটাডেটা (স্কিমার নাম, টেবিল-সংখ্যা) ফেরত দেয় — কখনো row payload নয়, যাতে
-- সংবেদনশীল ডেটা কখনো লগ/রিটার্ন-ভ্যালুতে না আসে।
--
-- ইনভেস্টিগেশন-ক্লোজার নিশ্চিত না থাকলে conservative TTL (ডিফল্ট ৩০ দিন) যথেষ্ট
-- সময় দেয়; একটি ৫-৬ দিন বয়সী স্কিমা (যেমন forensics_20261124) এই ফাংশনের
-- প্রথম রানেই ড্রপ হবে না — শুধু TTL পেরোনোর পরেই।
--
-- স্কিমার নাম থেকেই তারিখ বের করা হয় (forensics_YYYYMMDD), তৈরির সময় আলাদা
-- করে রেকর্ড রাখার দরকার নেই।

CREATE OR REPLACE FUNCTION fn_drop_expired_forensic_schemas(p_days integer DEFAULT 30)
RETURNS TABLE(dropped_schema text, table_count integer, schema_age_days integer)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    rec RECORD;
    v_schema_date date;
    v_age_days integer;
    v_table_count integer;
BEGIN
    IF p_days IS NULL OR p_days < 1 THEN
        RAISE EXCEPTION 'p_days must be >= 1 (got %)', p_days;
    END IF;

    FOR rec IN
        SELECT schema_name
        FROM information_schema.schemata
        WHERE schema_name ~ '^forensics_[0-9]{8}$'
    LOOP
        BEGIN
            v_schema_date := to_date(substring(rec.schema_name FROM 'forensics_([0-9]{8})'), 'YYYYMMDD');
        EXCEPTION WHEN OTHERS THEN
            -- নাম-প্যাটার্ন মিললেও তারিখ parse না হলে (malformed), skip — এই
            -- ফাংশন কখনো অনুমান করে ড্রপ করবে না।
            CONTINUE;
        END;

        v_age_days := CURRENT_DATE - v_schema_date;
        IF v_age_days < p_days THEN
            CONTINUE;  -- TTL এখনো পেরোয়নি
        END IF;

        SELECT count(*) INTO v_table_count
        FROM information_schema.tables
        WHERE table_schema = rec.schema_name;

        EXECUTE format('DROP SCHEMA IF EXISTS %I CASCADE', rec.schema_name);

        dropped_schema := rec.schema_name;
        table_count := v_table_count;
        schema_age_days := v_age_days;
        RETURN NEXT;
    END LOOP;
    RETURN;
END;
$$;

COMMENT ON FUNCTION fn_drop_expired_forensic_schemas(integer) IS
    'Issue #1193/#1047: drops forensics_YYYYMMDD schemas older than p_days (default 30). '
    'Returns only metadata (schema name, table count, age) — never row content. '
    'Scheduled from ops-maintenance.yml via scripts/ops/forensic_schema_retention.py.';

-- গ্র্যান্ট: শুধু service_role কল করতে পারবে (অন্যান্য retention RPC-এর মতোই)।
REVOKE ALL ON FUNCTION fn_drop_expired_forensic_schemas(integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION fn_drop_expired_forensic_schemas(integer) TO service_role;
