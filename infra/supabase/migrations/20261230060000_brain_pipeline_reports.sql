-- Phase 1B Compute Offload: Supabase results plane for Tiny Brain pipelines
-- বাংলা মন্তব্য: Stage-2 compare ও Colab LoRA training রিপোর্টগুলোর জন্য স্থায়ী
-- Supabase টেবিল (RLS চালু, শুধু service_role লিখতে পারবে)।

CREATE TABLE IF NOT EXISTS public.stage2_compare_reports (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id TEXT NOT NULL,
    commit_sha TEXT,
    runner_target TEXT NOT NULL DEFAULT 'colab-t4',
    cases_n INTEGER NOT NULL DEFAULT 0,
    models JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE public.stage2_compare_reports ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "service_role_all_stage2_compare_reports" ON public.stage2_compare_reports;
CREATE POLICY "service_role_all_stage2_compare_reports"
    ON public.stage2_compare_reports
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

CREATE TABLE IF NOT EXISTS public.brain_training_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id TEXT NOT NULL,
    commit_sha TEXT,
    spec_requested TEXT NOT NULL DEFAULT 't4',
    colab_mode TEXT NOT NULL DEFAULT 'smoke',
    ok BOOLEAN NOT NULL DEFAULT false,
    runtime_name TEXT,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE public.brain_training_runs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "service_role_all_brain_training_runs" ON public.brain_training_runs;
CREATE POLICY "service_role_all_brain_training_runs"
    ON public.brain_training_runs
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);
