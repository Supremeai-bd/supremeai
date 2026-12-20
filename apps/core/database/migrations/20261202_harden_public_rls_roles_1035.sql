-- বাংলা মন্তব্য: ইস্যু #1035 সমাধান — public স্কিমার সব RLS পলিসি থেকে {public} রোল সরিয়ে
-- সুনির্দিষ্ট authenticated / service_role রোলে সীমাবদ্ধ করা হয়েছে, এবং #1047 অনুযায়ী
-- forensics_20261124 স্কিমায় PUBLIC/anon/authenticated প্রিভিলেজ সম্পূর্ণ প্রত্যাহার করা হয়েছে।

ALTER POLICY "Users can manage their own conversations" ON public.conversations TO authenticated;
ALTER POLICY "memories_delete_own" ON public.memories TO authenticated;
ALTER POLICY "memories_insert_own" ON public.memories TO authenticated;
ALTER POLICY "memories_select_own" ON public.memories TO authenticated;
ALTER POLICY "memories_update_own" ON public.memories TO authenticated;
ALTER POLICY "memory_events_insert" ON public.memory_events TO authenticated;
ALTER POLICY "memory_events_select" ON public.memory_events TO authenticated;
ALTER POLICY "Users can manage messages in their conversations" ON public.messages TO authenticated;
ALTER POLICY "Users can read own bonus quota" ON public.user_bonus_quotas TO authenticated;
ALTER POLICY "Users can read own contributed keys" ON public.user_contributed_api_keys TO authenticated;
ALTER POLICY "Users can manage their own keys" ON public.user_keys TO authenticated;
ALTER POLICY "knowledge_base_service_read" ON public.knowledge_base TO authenticated, service_role;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'forensics_20261124') THEN
    EXECUTE 'REVOKE ALL ON SCHEMA forensics_20261124 FROM PUBLIC, anon, authenticated';
    EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA forensics_20261124 FROM PUBLIC, anon, authenticated';
  END IF;
END $$;
