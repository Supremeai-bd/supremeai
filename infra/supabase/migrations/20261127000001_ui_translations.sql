-- Dynamic UI Translations cache table (English-only bundle + on-demand LLM auto-translation)
CREATE TABLE IF NOT EXISTS public.ui_translations (
  lang_code TEXT PRIMARY KEY,
  translations JSONB NOT NULL DEFAULT '{}'::jsonb,
  source_hash TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.ui_translations ENABLE ROW LEVEL SECURITY;

-- Public read access so any visitor can load cached UI translations
DROP POLICY IF EXISTS "Allow public read ui_translations" ON public.ui_translations;
CREATE POLICY "Allow public read ui_translations"
  ON public.ui_translations
  FOR SELECT
  USING (true);

-- Service-role / backend can insert or update translations
DROP POLICY IF EXISTS "Allow service write ui_translations" ON public.ui_translations;
CREATE POLICY "Allow service write ui_translations"
  ON public.ui_translations
  FOR ALL
  USING (auth.role() = 'service_role')
  WITH CHECK (auth.role() = 'service_role');
