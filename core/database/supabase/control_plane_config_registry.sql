-- Migration: control_plane_config_registry.sql
-- Phase 3 — Dynamic Config Registry (Control-Plane DB SSOT)
-- Description: generic config_registry table covering B14–B22 config families
--              (label_policy / docs_source / notify_channel / dispatch_rule /
--              event_route / tool_annotation) as admin-decidable DB overrides.
--              Static code/config defaults remain as fail-closed fallback.

-- ============================================================================
-- 1. config_registry — generic admin-decidable config store (SSOT)
--    config_type: label_policy | docs_source | notify_channel
--                 | dispatch_rule | event_route | tool_annotation
--    config_key:  logical key within the type (e.g. "telegram", "default",
--                 "docs:core", "route:pr-merge")
--    config_value: JSONB — payload (shape depends on config_type)
--    priority:    higher wins on conflict (admin override)
--    enabled:     runtime switch without deleting the row
-- ============================================================================
CREATE TABLE IF NOT EXISTS public.config_registry (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    config_type   TEXT NOT NULL CHECK (config_type IN
                     ('label_policy','docs_source','notify_channel',
                      'dispatch_rule','event_route','tool_annotation')),
    config_key    TEXT NOT NULL,
    config_value  JSONB NOT NULL DEFAULT '{}'::jsonb,
    priority      INTEGER NOT NULL DEFAULT 100,
    enabled       BOOLEAN NOT NULL DEFAULT true,
    description   TEXT,
    updated_by    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Guard C4: (config_type, config_key) UNIQUE — duplicate configs blocked
    CONSTRAINT config_registry_type_key_unique UNIQUE (config_type, config_key)
);

CREATE INDEX IF NOT EXISTS idx_config_registry_type
    ON public.config_registry (config_type);

COMMENT ON TABLE public.config_registry IS
    'Dynamic config registry SSOT (Phase 3) — admin-decidable overrides over static config defaults, fail-closed fallback'
;

-- ============================================================================
-- 2. RLS enable (fail-closed — service_role ছাড়া কেউ লিখতে পারবে না)
-- ============================================================================
ALTER TABLE public.config_registry ENABLE ROW LEVEL SECURITY;

CREATE POLICY config_registry_service_role_all
    ON public.config_registry AS PERMISSIVE FOR ALL TO service_role USING (true) WITH CHECK (true);
