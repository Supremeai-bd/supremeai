-- বাংলা মন্তব্য: existing dictionary অক্ষত; per-key source hash দিয়ে নতুন/বদলানো key শনাক্ত।
ALTER TABLE public.ui_translations
  ADD COLUMN IF NOT EXISTS source_hashes jsonb NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS generation_token text,
  ADD COLUMN IF NOT EXISTS generation_until timestamptz,
  ADD COLUMN IF NOT EXISTS generation_after timestamptz,
  ADD COLUMN IF NOT EXISTS generation_source jsonb;

CREATE OR REPLACE FUNCTION public.ui_translation_snapshot(p_lang text)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  WITH source AS (
    SELECT translations FROM public.ui_translations WHERE lang_code = 'en'
  ), current_keys AS (
    SELECT e.key, e.value, t.translations -> e.key AS translated,
      t.source_hashes ->> e.key = md5(e.value::text) AS fresh
    FROM source s CROSS JOIN LATERAL jsonb_each(s.translations) e
    LEFT JOIN public.ui_translations t ON t.lang_code = p_lang
  ), valid AS (
    SELECT key, CASE WHEN p_lang = 'en' THEN value ELSE translated END AS value
    FROM current_keys
    WHERE p_lang = 'en' OR (fresh AND jsonb_typeof(translated) = 'string'
      AND btrim(translated #>> '{}') <> '')
  )
  SELECT jsonb_build_object(
    'source', (SELECT translations FROM source),
    'sourceVersion', (SELECT md5(translations::text) FROM source),
    'translations', COALESCE((SELECT jsonb_object_agg(key, value) FROM valid), '{}'::jsonb),
    'complete', EXISTS(SELECT 1 FROM source) AND NOT EXISTS(
      SELECT 1 FROM current_keys k WHERE NOT EXISTS(SELECT 1 FROM valid v WHERE v.key = k.key)),
    'missingKeys', COALESCE((SELECT jsonb_agg(key ORDER BY key) FROM current_keys k
      WHERE NOT EXISTS(SELECT 1 FROM valid v WHERE v.key = k.key)), '[]'::jsonb)
  );
$$;

CREATE OR REPLACE FUNCTION public.claim_ui_translation_batch(p_lang text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  snapshot jsonb;
  batch jsonb;
  token text;
BEGIN
  IF p_lang IS NULL OR p_lang = 'en' OR length(p_lang) > 35
    OR p_lang !~ '^[a-z]{2,3}(-[a-z0-9]{2,8})*$' THEN
    RAISE EXCEPTION 'invalid translation locale';
  END IF;
  INSERT INTO public.ui_translations(lang_code) VALUES(p_lang) ON CONFLICT(lang_code) DO NOTHING;
  PERFORM 1 FROM public.ui_translations WHERE lang_code = p_lang FOR UPDATE;
  IF EXISTS(SELECT 1 FROM public.ui_translations WHERE lang_code = p_lang AND
    (generation_until > now() OR generation_after > now())) THEN RETURN NULL; END IF;
  snapshot := public.ui_translation_snapshot(p_lang);
  IF snapshot -> 'source' = 'null'::jsonb OR (snapshot ->> 'complete')::boolean THEN RETURN NULL; END IF;
  -- বাংলা মন্তব্য: একটি request-এ সর্বোচ্চ ৪০ key ও ১৬KB source; পুরো dictionary paid call নয়।
  SELECT jsonb_object_agg(key, value) INTO batch FROM (
    SELECT key, value, sum(octet_length(key) + octet_length(value::text)) OVER(ORDER BY key) AS chars
    FROM jsonb_each(snapshot -> 'source') e
    WHERE snapshot -> 'missingKeys' ? key
    ORDER BY key LIMIT 40
  ) bounded WHERE chars <= 16000;
  IF batch IS NULL THEN RETURN NULL; END IF;
  token := gen_random_uuid()::text;
  UPDATE public.ui_translations SET generation_token = token,
    generation_until = now() + interval '90 seconds',
    generation_after = now() + interval '5 minutes', generation_source = batch
    WHERE lang_code = p_lang;
  RETURN jsonb_build_object('token', token, 'source', batch);
END;
$$;

CREATE OR REPLACE FUNCTION public.finish_ui_translation_batch(p_lang text, p_token text, p_values jsonb)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  target public.ui_translations%ROWTYPE;
  source jsonb;
  hashes jsonb;
BEGIN
  -- বাংলা মন্তব্য: source deploy ও batch finish একই lock-order; পুরোনো source থেকে commit নয়।
  SELECT translations INTO source FROM public.ui_translations WHERE lang_code = 'en' FOR SHARE;
  SELECT * INTO target FROM public.ui_translations WHERE lang_code = p_lang FOR UPDATE;
  IF target.generation_token IS DISTINCT FROM p_token OR p_token IS NULL
    OR target.generation_until <= now() THEN RETURN false; END IF;
  IF p_values IS NULL THEN
    UPDATE public.ui_translations SET generation_token = NULL, generation_until = NULL,
      generation_source = NULL WHERE lang_code = p_lang;
    RETURN false;
  END IF;
  IF jsonb_typeof(p_values) <> 'object' OR NOT EXISTS(SELECT 1 FROM jsonb_each(p_values))
    OR EXISTS(SELECT 1 FROM jsonb_each(p_values) e WHERE jsonb_typeof(e.value) <> 'string'
      OR btrim(e.value #>> '{}') = '' OR NOT (target.generation_source ? e.key))
    OR EXISTS(SELECT 1 FROM jsonb_each(target.generation_source) e
      WHERE NOT (p_values ? e.key) OR source -> e.key IS DISTINCT FROM e.value) THEN
    RETURN false;
  END IF;
  SELECT jsonb_object_agg(key, md5(value::text)) INTO hashes FROM jsonb_each(target.generation_source);
  UPDATE public.ui_translations SET translations = translations || p_values,
    source_hashes = source_hashes || hashes, updated_at = now(),
    generation_token = NULL, generation_until = NULL, generation_source = NULL,
    generation_after = now() + interval '2 seconds' WHERE lang_code = p_lang;
  RETURN true;
END;
$$;

-- বাংলা মন্তব্য: browser role কখনো lock/commit বা service-only snapshot RPC চালাতে পারবে না।
REVOKE ALL ON FUNCTION public.ui_translation_snapshot(text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.claim_ui_translation_batch(text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.finish_ui_translation_batch(text, text, jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.ui_translation_snapshot(text) TO service_role;
GRANT EXECUTE ON FUNCTION public.claim_ui_translation_batch(text) TO service_role;
GRANT EXECUTE ON FUNCTION public.finish_ui_translation_batch(text, text, jsonb) TO service_role;
