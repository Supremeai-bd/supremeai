-- Tiny Brain PR-review triage shadow telemetry (2026-12-26, TINY-BRAIN-PR-REVIEW-PLAN P0).
-- Repo record pattern (cf. 20261226120000_brain_shadow_comparisons.sql): apply live via
-- Supabase migration before the CI shadow writer activates; until then writes fail-open.
--
-- Rows contain ONLY bounded identifiers/scores (tier names, scores, reason codes) —
-- never raw diffs/prompts/titles. Written best-effort by ops/ci/ai_pr_review.py
-- (brain_pr_triage.record_shadow) with the service-role key; RLS on, no policies.

CREATE TABLE public.pr_review_shadow (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  repo text,
  pr_number integer,
  head_sha text,
  diff_fp text,
  brain_tier text,
  brain_recommendation text,
  brain_value integer,
  brain_risk integer,
  brain_confidence integer,
  brain_abstain boolean NOT NULL DEFAULT false,
  brain_reasons jsonb NOT NULL DEFAULT '[]'::jsonb,
  panel_recommendation text,
  panel_value integer,
  agree boolean,
  model_version text,
  created_at timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE public.pr_review_shadow IS 'Tiny Brain PR-review triage shadow telemetry (brain prediction vs LLM panel verdict; bounded scores only, never raw diffs). Written best-effort by CI via service role; fail-open when absent.';

CREATE INDEX pr_review_shadow_created_at_idx
  ON public.pr_review_shadow (created_at DESC);

CREATE INDEX pr_review_shadow_model_idx
  ON public.pr_review_shadow (model_version, created_at DESC);

ALTER TABLE public.pr_review_shadow ENABLE ROW LEVEL SECURITY;
