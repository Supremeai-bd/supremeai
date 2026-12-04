-- Migration: control_plane_dynamic_tools.sql
-- Phase 1 — Dynamic Tool Access System (Control-Plane DB SSOT)
-- Description: system_configs (key-value SSOT), tool_access_policy (admin grants),
--              tools_registry schema fix (Phase-1 columns).

-- ============================================================================
-- 1. system_configs — general key-value configuration SSOT
-- ============================================================================
CREATE TABLE IF NOT EXISTS public.system_configs (
    config_key    TEXT PRIMARY KEY,
    config_value  JSONB NOT NULL DEFAULT '{}'::jsonb,
    description   TEXT,
    updated_by    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE public.system_configs IS 'Control-Plane key-value configuration SSOT (Dynamic Tool Access Phase 1)';

-- ============================================================================
-- 2. tool_access_policy — admin-driven dynamic tool grants (SSOT)
--    scope_type: role | client | profile — উপরের scope override করে নিচের
-- ============================================================================
CREATE TABLE IF NOT EXISTS public.tool_access_policy (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scope_type  TEXT NOT NULL CHECK (scope_type IN ('role', 'client', 'profile')),
    scope_value TEXT NOT NULL,
    tool_name   TEXT NOT NULL,
    effect      TEXT NOT NULL CHECK (effect IN ('allow', 'deny')),
    priority    INTEGER NOT NULL DEFAULT 100,
    updated_by  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- বাংলা মন্তব্য: একই scope+tool-এ একাধিক grant অবৈধ — UNIQUE constraint বাধা দেয় (guard C4)
    CONSTRAINT tool_access_policy_scope_tool_unique UNIQUE (scope_type, scope_value, tool_name)
);

CREATE INDEX IF NOT EXISTS idx_tool_access_policy_scope
    ON public.tool_access_policy (scope_type, scope_value);
CREATE INDEX IF NOT EXISTS idx_tool_access_policy_tool
    ON public.tool_access_policy (tool_name);

COMMENT ON TABLE public.tool_access_policy IS 'Dynamic tool-access grants — admin SSOT (layered: client ← role ← profile ← static ← deny)';

-- ============================================================================
-- 3. tools_registry — Phase-1 schema fix (legacy columns + নতুন columns)
--    বাংলা মন্তব্য: আগে TS কোড (input_schema, handler_type, handler_config,
--    risk_level, enabled, status) চাইত — এগুলো না থাকায় dynamic tools dead হয়েছিল।
--    এখন ALTER ADD COLUMN — legacy data অক্ষত থাকে, নতুন dynamic tools ঠিক চলে।
-- ============================================================================
ALTER TABLE public.tools_registry
    ADD COLUMN IF NOT EXISTS input_schema   JSONB,
    ADD COLUMN IF NOT EXISTS handler_type   TEXT CHECK (handler_type IN ('http', 'stdio', 'webhook')),
    ADD COLUMN IF NOT EXISTS handler_config JSONB,
    ADD COLUMN IF NOT EXISTS risk_level     TEXT CHECK (risk_level IN ('R0', 'R1', 'R2', 'R3', 'R4', 'R5', 'R6')),
    ADD COLUMN IF NOT EXISTS enabled        BOOLEAN,
    ADD COLUMN IF NOT EXISTS status         TEXT;

-- বাংলা মন্তব্য: is_active=false এবং enabled=false উভয় থাকলে ব্লক করার জন্য trigger না দিয়ে
-- কোড-side normalize করা হয়েছে (tool.registry.ts normalizeToolRow) — এক জায়গায় নীতি।

-- ============================================================================
-- 4. RLS enable (fail-closed — service_role ছাড়া কেউ লিখতে পারবে না)
-- ============================================================================
ALTER TABLE public.system_configs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tool_access_policy ENABLE ROW LEVEL SECURITY;

-- service_role-এর জন্য সর্বোচ্চ প্রবেশাধিকার (Control-Plane DB Client দিয়ে চলে)
CREATE POLICY IF NOT EXISTS system_configs_service_role_all
    ON public.system_configs AS PERMISSIVE FOR ALL TO service_role USING (true) WITH CHECK (true);

CREATE POLICY IF NOT EXISTS tool_access_policy_service_role_all
    ON public.tool_access_policy AS PERMISSIVE FOR ALL TO service_role USING (true) WITH CHECK (true);

-- tools_registry-এ নতুন columns-এ RLS আগে থেকে আছে; service_role প্রবেশাধিকার অক্ষত
