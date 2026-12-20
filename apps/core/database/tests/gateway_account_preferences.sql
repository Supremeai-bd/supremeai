-- বাংলা মন্তব্য: isolated PostgreSQL-এ legacy schema + migration load-এর পরে চালাও; শেষে fixture rollback।
BEGIN;
DO $$
DECLARE
  first jsonb;
  second jsonb;
BEGIN
  first := public.patch_gateway_preferences('account-test-a',
    '{"studio_settings":{"language":"bn"}}', '{"studio_settings":{"name":"legacy","language":"en"}}');
  IF first #>> '{preferences,studio_settings,language}' <> 'bn'
    OR first #>> '{preferences,studio_settings,name}' <> 'legacy' THEN
    RAISE EXCEPTION 'first write must seed and recursively merge';
  END IF;
  second := public.patch_gateway_preferences('account-test-a',
    '{"voice_tts_config":{"language":"it"}}', '{"studio_settings":{"language":"WRONG"}}');
  IF second #>> '{preferences,studio_settings,language}' <> 'bn'
    OR second #>> '{preferences,voice_tts_config,language}' <> 'it' THEN
    RAISE EXCEPTION 'later patch or seed overwrote existing account fields';
  END IF;
  PERFORM public.patch_gateway_preferences('account-test-a', '{}', '{}', 'hide_tool', 'browser');
  first := public.patch_gateway_preferences('account-test-a', '{}', '{}', 'hide_tool', 'deployer');
  IF first #> '{preferences,hidden_tool_cards}' <> '["browser","deployer"]'::jsonb THEN
    RAISE EXCEPTION 'hide actions lost another tool';
  END IF;
  first := public.patch_gateway_preferences('account-test-a', '{}', '{}', 'hide_tool', 'browser');
  IF first #> '{preferences,hidden_tool_cards}' <> '["browser","deployer"]'::jsonb THEN
    RAISE EXCEPTION 'hide must deduplicate';
  END IF;
  first := public.patch_gateway_preferences('account-test-a', '{}', '{}', 'unhide_tool', 'browser');
  IF first #> '{preferences,hidden_tool_cards}' <> '["deployer"]'::jsonb THEN
    RAISE EXCEPTION 'unhide must preserve unrelated tools';
  END IF;
  PERFORM public.patch_gateway_preferences('account-test-b', '{"studio_settings":{"language":"fr"}}');
  IF (SELECT preferences #>> '{studio_settings,language}' FROM public.user_preferences WHERE user_id='account-test-a') <> 'bn' THEN
    RAISE EXCEPTION 'cross-account overwrite';
  END IF;
  first := public.patch_gateway_preferences('account-test-a', '{"user_id":"spoof","action":"hide_tool","tool_id":"bad"}');
  IF first -> 'preferences' ?| ARRAY['user_id','action','tool_id'] THEN
    RAISE EXCEPTION 'transport keys persisted';
  END IF;
  IF has_function_privilege('anon', 'public.patch_gateway_preferences(text,jsonb,jsonb,text,text)', 'EXECUTE')
    OR has_function_privilege('authenticated', 'public.patch_gateway_preferences(text,jsonb,jsonb,text,text)', 'EXECUTE')
    OR NOT has_function_privilege('service_role', 'public.patch_gateway_preferences(text,jsonb,jsonb,text,text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'RPC execute grants unsafe';
  END IF;
  BEGIN
    PERFORM public.patch_gateway_preferences('bad', '[]');
    RAISE EXCEPTION 'invalid patch accepted';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM = 'invalid patch accepted' THEN RAISE; END IF;
  END;
END;
$$;
ROLLBACK;
