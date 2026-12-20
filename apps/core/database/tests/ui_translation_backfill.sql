-- বাংলা মন্তব্য: migration apply-করা disposable database-এ চালাতে হবে; production test নয়।
BEGIN;
INSERT INTO public.ui_translations(lang_code, translations) VALUES
  ('en', '{"a":"Hello {name}","b":"Send"}'),
  ('fr', '{}') ON CONFLICT(lang_code) DO UPDATE SET translations = excluded.translations,
    source_hashes = '{}', generation_token = NULL, generation_until = NULL, generation_after = NULL;
DO $$
DECLARE job jsonb; result jsonb;
BEGIN
  job := public.claim_ui_translation_batch('fr');
  ASSERT job -> 'source' = '{"a":"Hello {name}","b":"Send"}'::jsonb;
  ASSERT public.claim_ui_translation_batch('fr') IS NULL, 'duplicate lease';
  ASSERT NOT public.finish_ui_translation_batch('fr', 'wrong-token', '{"a":"Salut {name}","b":"Envoyer"}'), 'token mismatch';
  ASSERT NOT public.finish_ui_translation_batch('fr', job ->> 'token', '{"a":"Salut {name}"}'), 'partial batch accepted';
  ASSERT public.finish_ui_translation_batch('fr', job ->> 'token', '{"a":"Salut {name}","b":"Envoyer"}');
  result := public.ui_translation_snapshot('fr');
  ASSERT (result ->> 'complete')::boolean;
  ASSERT result -> 'translations' = '{"a":"Salut {name}","b":"Envoyer"}'::jsonb;
  UPDATE public.ui_translations SET translations = '{"a":"Hello {name}","b":"Send now","c":"New"}' WHERE lang_code = 'en';
  result := public.ui_translation_snapshot('fr');
  ASSERT result -> 'missingKeys' = '["b","c"]'::jsonb, 'source invalidation';
  ASSERT result -> 'translations' = '{"a":"Salut {name}"}'::jsonb, 'stale value exposed';
  UPDATE public.ui_translations SET generation_after = NULL WHERE lang_code = 'fr';
  job := public.claim_ui_translation_batch('fr');
  ASSERT job -> 'source' = '{"b":"Send now","c":"New"}'::jsonb;
  UPDATE public.ui_translations SET translations = translations || '{"c":"Changed"}' WHERE lang_code = 'en';
  ASSERT NOT public.finish_ui_translation_batch('fr', job ->> 'token', '{"b":"Envoyer","c":"Nouveau"}'), 'source race';
  UPDATE public.ui_translations SET generation_until = now() - interval '1 minute' WHERE lang_code = 'fr';
  ASSERT NOT public.finish_ui_translation_batch('fr', job ->> 'token', '{"b":"Envoyer","c":"Nouveau"}'), 'expired lease';
  UPDATE public.ui_translations SET generation_until = NULL, generation_after = NULL WHERE lang_code = 'fr';
  job := public.claim_ui_translation_batch('fr');
  PERFORM public.finish_ui_translation_batch('fr', job ->> 'token', NULL);
  ASSERT public.claim_ui_translation_batch('fr') IS NULL, 'failure cooldown';
  ASSERT NOT has_function_privilege('anon', 'public.claim_ui_translation_batch(text)', 'EXECUTE');
  ASSERT NOT has_function_privilege('authenticated', 'public.finish_ui_translation_batch(text,text,jsonb)', 'EXECUTE');
  ASSERT has_function_privilege('service_role', 'public.finish_ui_translation_batch(text,text,jsonb)', 'EXECUTE');
END;
$$;
ROLLBACK;
