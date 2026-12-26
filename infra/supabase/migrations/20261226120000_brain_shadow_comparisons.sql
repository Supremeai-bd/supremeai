-- Tiny Brain shadow-mode planner comparison telemetry.
-- Applied live via Supabase migration "brain_shadow_comparisons" (2026-12-26);
-- this file is the repo record so fresh environments reproduce the table.
--
-- Rows contain ONLY bounded identifiers/scores (intent names, difference
-- field names, classifier, confidence, abstain flag) — never raw prompts.
-- Written best-effort by the brain service with the service-role key;
-- RLS is enabled with no policies (service role bypasses RLS).

CREATE TABLE public.brain_shadow_comparisons (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  decision_id text,
  tenant_id text,
  agree boolean NOT NULL,
  differences jsonb NOT NULL DEFAULT '[]'::jsonb,
  legacy_intent text,
  semantic_intent text,
  semantic_classifier text,
  semantic_confidence double precision,
  semantic_abstain boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE public.brain_shadow_comparisons IS 'Tiny Brain shadow-mode planner comparison telemetry (bounded identifiers/scores only, never raw prompts). Written best-effort by the brain service via service role.';

CREATE INDEX brain_shadow_comparisons_created_at_idx
  ON public.brain_shadow_comparisons (created_at DESC);

ALTER TABLE public.brain_shadow_comparisons ENABLE ROW LEVEL SECURITY;
