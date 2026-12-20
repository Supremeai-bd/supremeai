-- Supabase Vault → ApiKeyVault bridge (Refs #1742; fixes #1745).
-- বাংলা: #1745 `client.table("decrypted_secrets")` ডাকত — কিন্তু PostgREST শুধু exposed
-- schema (public) দেখে, `vault` schema নয়, আর যে helper (`get_control_plane_client`)
-- import করত সেটা কোথাও নেই — তাই lookup সবসময় নীরবে None দিত।
-- এখানে একটা সংকীর্ণ SECURITY DEFINER RPC:
--   * শুধু `<provider>_<slot>_api_key` নামের secret পড়া যায় (regex guard) — vault-এর
--     অন্য secret (যেমন alert_channel_*) এই পথে কখনো বের হয় না
--   * শুধু service_role EXECUTE করতে পারে (anon/authenticated/PUBLIC revoke)
--   * search_path খালি — schema-qualified নাম, hijack অসম্ভব
-- Idempotent (CREATE OR REPLACE + REVOKE/GRANT) — দ্বিতীয় account-এ migrate করলেও নিরাপদ।

CREATE OR REPLACE FUNCTION public.vault_get_api_key(p_name text)
RETURNS text
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
  SELECT ds.decrypted_secret
  FROM vault.decrypted_secrets AS ds
  WHERE p_name ~ '^[a-z0-9]+(_[a-z0-9]+)*_api_key$'
    AND ds.name = p_name
  LIMIT 1
$$;

REVOKE ALL ON FUNCTION public.vault_get_api_key(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.vault_get_api_key(text) TO service_role;

COMMENT ON FUNCTION public.vault_get_api_key(text) IS
  'Service-role-only read of vault secrets named <provider>_<slot>_api_key (core/api_key_vault.py).';
