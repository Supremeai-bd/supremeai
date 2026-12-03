-- বাংলা মন্তব্য: existing user_preferences-ই account SSOT; আলাদা table/locale column নয়।
ALTER TABLE public.user_preferences ADD COLUMN IF NOT EXISTS preferences jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE OR REPLACE FUNCTION public.merge_gateway_preference_objects(p_old jsonb, p_new jsonb)
RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path = public, pg_temp AS $$
  SELECT COALESCE(jsonb_object_agg(key, CASE
    WHEN jsonb_typeof(p_old -> key) = 'object' AND jsonb_typeof(p_new -> key) = 'object'
      THEN public.merge_gateway_preference_objects(p_old -> key, p_new -> key)
    WHEN p_new ? key THEN p_new -> key ELSE p_old -> key END), '{}'::jsonb)
  FROM (SELECT jsonb_object_keys(p_old) AS key UNION SELECT jsonb_object_keys(p_new)) keys;
$$;

CREATE OR REPLACE FUNCTION public.patch_gateway_preferences(
  p_user_id text, p_patch jsonb, p_seed jsonb DEFAULT '{}'::jsonb,
  p_action text DEFAULT NULL, p_tool_id text DEFAULT NULL
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  current jsonb;
  cards jsonb;
  result jsonb;
BEGIN
  IF p_user_id IS NULL OR btrim(p_user_id) = '' OR length(p_user_id) > 200
    OR p_patch IS NULL OR jsonb_typeof(p_patch) <> 'object'
    OR p_seed IS NULL OR jsonb_typeof(p_seed) <> 'object'
    OR octet_length(p_patch::text) > 512000 OR octet_length(p_seed::text) > 512000 THEN
    RAISE EXCEPTION 'invalid account preference payload';
  END IF;
  IF p_action IS NOT NULL AND (p_action NOT IN ('hide_tool', 'unhide_tool')
    OR p_tool_id IS NULL OR length(p_tool_id) NOT BETWEEN 1 AND 128) THEN
    RAISE EXCEPTION 'invalid tool action';
  END IF;
  -- বাংলা মন্তব্য: শুধুমাত্র missing row-এ legacy seed; conflict হলে DB-র existing preference জেতে।
  INSERT INTO public.user_preferences(user_id, preferences)
    VALUES(p_user_id, p_seed - ARRAY['user_id','action','tool_id']) ON CONFLICT(user_id) DO NOTHING;
  SELECT COALESCE(preferences, '{}'::jsonb) INTO current FROM public.user_preferences WHERE user_id = p_user_id FOR UPDATE;
  IF jsonb_typeof(current) <> 'object' THEN
    RAISE EXCEPTION 'invalid stored account preference object';
  END IF;
  current := public.merge_gateway_preference_objects(current, p_patch - ARRAY['user_id','action','tool_id']);
  IF p_action IS NOT NULL THEN
    cards := CASE WHEN jsonb_typeof(current -> 'hidden_tool_cards') = 'array'
      THEN current -> 'hidden_tool_cards' ELSE '[]'::jsonb END;
    IF p_action = 'hide_tool' AND NOT cards ? p_tool_id THEN
      cards := cards || jsonb_build_array(p_tool_id);
    ELSIF p_action = 'unhide_tool' THEN
      SELECT COALESCE(jsonb_agg(value ORDER BY ord), '[]'::jsonb) INTO cards
        FROM jsonb_array_elements(cards) WITH ORDINALITY items(value, ord)
        WHERE value <> to_jsonb(p_tool_id);
    END IF;
    current := jsonb_set(current, '{hidden_tool_cards}', cards);
  END IF;
  UPDATE public.user_preferences SET preferences = current, updated_at = now()
    WHERE user_id = p_user_id
    RETURNING jsonb_build_object('user_id', user_id, 'preferences', preferences, 'updated_at', updated_at) INTO result;
  RETURN result;
END;
$$;

-- বাংলা মন্তব্য: caller identity application-এ verified; browser সরাসরি arbitrary user RPC চালাতে পারবে না।
REVOKE ALL ON FUNCTION public.merge_gateway_preference_objects(jsonb, jsonb) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.patch_gateway_preferences(text, jsonb, jsonb, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.patch_gateway_preferences(text, jsonb, jsonb, text, text) TO service_role;
