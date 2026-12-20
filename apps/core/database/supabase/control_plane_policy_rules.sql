-- Migration: control_plane_policy_rules.sql
-- Phase 2 — Dynamic Policy Rules (Control-Plane DB SSOT)
-- Description: generic policy_rules table covering B5–B13 rule families
--              (provider / service_circle / capability / remediation / tier /
--              signal / improvement / autonomy / approval) as admin-decidable
--              DB overrides. Static code arrays remain as fail-closed fallback.

-- ============================================================================
-- 1. policy_rules — generic admin-decidable rule store (SSOT)
--    rule_type:   provider | service_circle | capability | remediation
--                 | tier | signal | improvement | autonomy | approval
--    config:      JSONB — rule payload (shape depends on rule_type)
--    priority:    higher wins on conflict (admin override)
--    enabled:     runtime switch without deleting the row
-- ============================================================================
CREATE TABLE IF NOT EXISTS public.policy_rules (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    rule_type   TEXT NOT NULL CHECK (rule_type IN
                   ('provider','service_circle','capability','remediation',
                    'tier','signal','improvement','autonomy','approval')),
    rule_id     TEXT NOT NULL,
    config      JSONB NOT NULL DEFAULT '{}'::jsonb,
    priority    INTEGER NOT NULL DEFAULT 100,
    enabled     BOOLEAN NOT NULL DEFAULT true,
    description TEXT,
    updated_by  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Guard C4: (rule_type, rule_id) UNIQUE — duplicate rules blocked
    CONSTRAINT policy_rules_type_id_unique UNIQUE (rule_type, rule_id)
);

CREATE INDEX IF NOT EXISTS idx_policy_rules_type
    ON public.policy_rules (rule_type);

COMMENT ON TABLE public.policy_rules IS
    'Dynamic policy rules SSOT (Phase 2) — admin-decidable overrides over static code defaults, fail-closed fallback'
;

-- ============================================================================
-- 2. RLS enable (fail-closed — service_role ছাড়া কেউ লিখতে পারবে না)
-- ============================================================================
ALTER TABLE public.policy_rules ENABLE ROW LEVEL SECURITY;

CREATE POLICY policy_rules_service_role_all
    ON public.policy_rules AS PERMISSIVE FOR ALL TO service_role USING (true) WITH CHECK (true);
