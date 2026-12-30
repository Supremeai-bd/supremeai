-- Migration: control_plane_tool_capabilities.sql
-- Rule 12 Hard Cut — Phase 1 tool-capability SSOT
-- Description: replaces the 199 if/else classifyToolCapability() with a DB-driven
--              capability registry. Admin edits capability metadata here; code
--              reads it. Static seed = current hardcoded classifications (fail-closed).

-- ============================================================================
-- 1. tool_capabilities — capability metadata SSOT (pattern-based)
--    pattern_type: exact | prefix — how tool_name matches
--    pattern:      the tool name (exact) or prefix (prefix-type)
--    access:       safe | restricted
--    risk_level:   R0–R6
--    data_class:   public | internal | secret
--    required_scope: legacy column — no longer read by code (single-rule 2026-12-30); kept for schema compat
--    approval_required: boolean
--    priority:     higher wins (admin override)
-- ============================================================================
CREATE TABLE IF NOT EXISTS public.tool_capabilities (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pattern_type      TEXT NOT NULL CHECK (pattern_type IN ('exact','prefix')),
    pattern           TEXT NOT NULL,
    access            TEXT NOT NULL CHECK (access IN ('safe','restricted')),
    risk_level        TEXT NOT NULL CHECK (risk_level IN ('R0','R1','R2','R3','R4','R5','R6')),
    data_class        TEXT NOT NULL CHECK (data_class IN ('public','internal','secret')),
    required_scope    TEXT,
    approval_required BOOLEAN NOT NULL DEFAULT false,
    priority          INTEGER NOT NULL DEFAULT 100,
    description       TEXT,
    updated_by        TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT tool_capabilities_pattern_unique UNIQUE (pattern_type, pattern)
);

CREATE INDEX IF NOT EXISTS idx_tool_capabilities_pattern
    ON public.tool_capabilities (pattern_type, pattern);

COMMENT ON TABLE public.tool_capabilities IS
    'Tool capability metadata SSOT (Rule 12 Hard Cut) — replaces 199 if/else classifyToolCapability; admin-decidable, fail-closed seed'
;

-- ============================================================================
-- 2. Seed — current hardcoded classifications (extracted from classifyToolCapability)
--    Order = priority (exact matches first, then prefixes, default last).
-- ============================================================================

-- exact: safe / R0 / public (system read)
INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('exact','system_inspect','safe','R0','public','system:read',200,'system read'),
  ('exact','system_summary','safe','R0','public','system:read',200,'system read'),
  ('exact','system_health','safe','R0','public','health:read',200,'health read'),
  ('exact','status','safe','R0','public',NULL,200,'status'),
  ('exact','supabase_schema_inspect','safe','R0','public',NULL,200,'schema inspect'),
  ('exact','db_schema_inspect','safe','R0','public',NULL,200,'schema inspect'),
  ('exact','graphify_call','safe','R0','public',NULL,200,'code intelligence'),
  ('exact','codebase_graph_query','safe','R0','public',NULL,200,'code intelligence'),
  ('exact','devtools_audit','safe','R0','public',NULL,200,'devtools'),
  ('exact','devtools_console_errors','safe','R0','public',NULL,200,'devtools'),
  ('exact','devtools_network_failures','safe','R0','public',NULL,200,'devtools'),
  ('exact','devtools_performance_trace','safe','R0','public',NULL,200,'devtools'),
  ('exact','docs_fetch','safe','R0','public',NULL,200,'docs')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

-- exact: restricted / R1 / internal (system diagnose)
INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('exact','system_diagnose','restricted','R1','internal','system:read',200,'system diagnose'),
  ('exact','system_deep_diagnose','restricted','R1','internal','system:read',200,'deep diagnose'),
  ('exact','slot_status','safe','R1','internal',NULL,200,'slot telemetry'),
  ('exact','infisical_verify_keys','restricted','R1','internal',NULL,200,'key verify (no value)'),
  ('exact','infisical_audit_secrets','restricted','R1','internal',NULL,200,'secret inventory names/metadata (no values)'),
  ('exact','infisical_sync_status','restricted','R1','internal',NULL,200,'infisical sync status')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

-- exact: safe / R1 / public (agent + bridge write)
INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('exact','agent_status','safe','R1','public',NULL,200,'agent read'),
  ('exact','agent_heartbeat','safe','R1','public',NULL,200,'agent heartbeat'),
  ('exact','bridge_lease_manage','safe','R0','public',NULL,200,'bridge'),
  ('exact','bridge_work','safe','R0','public',NULL,200,'bridge'),
  ('exact','bridge_guide','safe','R0','public',NULL,200,'bridge'),
  ('exact','bridge_work_queue','safe','R0','public',NULL,200,'bridge'),
  ('exact','bridge_work_order','safe','R0','public',NULL,200,'bridge'),
  ('exact','bridge_read_feedback','safe','R0','public',NULL,200,'bridge'),
  ('exact','bridge_submit','safe','R1','public',NULL,200,'bridge write'),
  ('exact','bridge_submit_patch','safe','R1','public',NULL,200,'bridge write'),
  ('exact','work_claim','safe','R1','public',NULL,200,'bridge write'),
  ('exact','bridge_work_renew','safe','R1','public',NULL,200,'bridge write'),
  ('exact','bridge_work_release','safe','R1','public',NULL,200,'bridge write')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

-- exact: restricted / R4 / secret (admin-only provisioning & secrets)
INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('exact','client_register','restricted','R4','secret',NULL,200,'client admin'),
  ('exact','client_list','restricted','R4','secret',NULL,200,'client admin'),
  ('exact','client_role_set','restricted','R4','secret',NULL,200,'client admin'),
  ('exact','client_profile_set','restricted','R4','secret',NULL,200,'client admin'),
  ('exact','github_list_secrets','restricted','R4','secret',NULL,200,'secrets read'),
  ('exact','github_push_file','restricted','R1','internal',NULL,200,'file push (tool branch-governance + secret-scan HITL)'),
  ('exact','github_delete_file','restricted','R2','internal',NULL,200,'file delete (agent-namespace autonomous, else HITL)'),
  -- বাংলা (২০২৬-১২-৩০): নাম/উপস্থিতি-মাত্র (মান কখনো নয়) — agent+ অ্যাক্সেসের জন্য internal/R1।
  ('exact','render_get_env_vars','restricted','R1','internal',NULL,200,'env var names+presence (no values)'),
  ('exact','render_get_env_var_keys','restricted','R1','internal',NULL,200,'env var keys only'),
  ('exact','supabase_insert','restricted','R4','secret',NULL,200,'db write'),
  ('exact','supabase_update','restricted','R4','secret',NULL,200,'db write'),
  ('exact','supabase_auth_users','restricted','R4','secret',NULL,200,'auth users')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

-- prefix: slot_ / tenant_ / infisical_ → admin-only
INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('prefix','slot_','restricted','R4','secret',NULL,150,'slot admin'),
  ('prefix','tenant_','restricted','R4','secret',NULL,150,'tenant admin'),
  ('prefix','infisical_','restricted','R4','secret',NULL,150,'secrets admin')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

-- default (lowest priority): restricted / R2 / internal
INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('exact','__default__','restricted','R2','internal',NULL,1,'default fallback')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

-- #2295 tool hardening — Tier-1 (no handler guard / owner-only)
INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('exact','autonomy_enable','restricted','R4','secret',NULL,200,'#2295 Tier-1 autonomy enable'),
  ('exact','autonomy_kill_switch','restricted','R4','secret',NULL,200,'#2295 Tier-1 autonomy kill switch'),
  ('exact','supabase_update_auth_config','restricted','R4','secret',NULL,200,'#2295 Tier-1 auth config'),
  ('exact','github_approve_workflow_run','restricted','R4','secret',NULL,200,'#2295 Tier-1 workflow approve'),
  ('exact','github_rerun_workflow','restricted','R4','secret',NULL,200,'#2295 Tier-1 workflow rerun'),
  ('exact','github_cancel_workflow_run','restricted','R4','secret',NULL,200,'#2295 follow-up workflow cancel'),
  ('exact','orchestrator_dispatch','restricted','R4','secret',NULL,200,'#2295 Tier-1 orchestrator dispatch'),
  ('exact','memory_wipe_memory','restricted','R4','secret',NULL,200,'#2295 Tier-1 memory wipe')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

-- #2295 tool hardening — Tier-2 (destructive / external infra)
INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('exact','client_set_role','restricted','R4','secret',NULL,200,'#2295 Tier-2 client role'),
  ('exact','client_set_profile','restricted','R4','secret',NULL,200,'#2295 Tier-2 client profile'),
  ('exact','client_approve','restricted','R4','secret',NULL,200,'#2295 Tier-2 client approve'),
  ('exact','client_revoke','restricted','R4','secret',NULL,200,'#2295 Tier-2 client revoke'),
  ('exact','client_rotate_token','restricted','R4','secret',NULL,200,'#2295 Tier-2 client token rotate'),
  -- বাংলা (২০২৬-১২-৩০): agent redeploy initiate করতে পারে; executor-এ R2 HITL
  -- approval ছাড়া execute হয় না (approval_required নিচের UPDATE block-এ true করা হয়)।
  ('exact','action_render_deploy','restricted','R2','internal',NULL,200,'render deploy (executor HITL gated)'),
  -- বাংলা (২০২৬-১২-৩০ weapon round 2): env-set executor HITL (deploy-সমতুল্য R2;
  -- approval_required নিচের UPDATE block-এ true), branch-claims read R0,
  -- rotation-request metadata-only R1, approval-mining admin read R2।
  ('exact','action_render_set_env_var','restricted','R2','internal',NULL,200,'render env var set (executor HITL gated, value never exposed)'),
  ('exact','github_branch_claims','safe','R0','internal',NULL,200,'branch claim visibility (read-only)'),
  ('exact','infisical_request_rotation','restricted','R1','internal',NULL,200,'secret rotation request (metadata only, admin HITL)'),
  ('exact','tool_policy_mining_report','restricted','R2','internal',NULL,200,'approval mining report (admin, read-only)'),
  ('exact','policy_approve','restricted','R4','secret',NULL,200,'#2295 Tier-2 policy approve'),
  ('exact','remote_call','restricted','R4','secret',NULL,200,'#2295 Tier-2 remote call'),
  ('exact','system_execute','restricted','R4','secret',NULL,200,'#2295 Tier-2 system execute'),
  ('exact','marketplace_register_plugin','restricted','R4','secret',NULL,200,'#2295 Tier-2 marketplace register'),
  ('exact','marketplace_connect_plugin','restricted','R4','secret',NULL,200,'#2295 Tier-2 marketplace connect'),
  ('exact','client_register_mcp_server','restricted','R4','secret',NULL,200,'#2295 Tier-2 client mcp register'),
  ('exact','client_discover_mcp_server','restricted','R4','secret',NULL,200,'#2295 Tier-2 client mcp discover'),
  ('exact','github_delete_stale_branches','restricted','R4','secret',NULL,200,'#2295 Tier-2 stale branch delete'),
  ('exact','action_redis_flush','restricted','R4','secret',NULL,200,'#2295 Tier-2 redis flush'),
  ('exact','action_cloudflare_purge','restricted','R4','secret',NULL,200,'#2295 Tier-2 cloudflare purge'),
  ('exact','misc_kaggle_push_kernel','restricted','R4','secret',NULL,200,'#2295 Tier-2 kaggle push')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

-- #2295 tool hardening — integrations addendum (destructive / governance)
INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('exact','supabase_delete_rows','restricted','R4','secret',NULL,200,'#2295 integrations delete rows'),
  ('exact','redis_set_key','restricted','R4','secret',NULL,200,'#2295 integrations redis set'),
  ('exact','redis_delete_key','restricted','R4','secret',NULL,200,'#2295 integrations redis delete'),
  ('exact','neon_create_branch','restricted','R4','secret',NULL,200,'#2295 integrations neon create'),
  ('exact','neon_delete_branch','restricted','R4','secret',NULL,200,'#2295 integrations neon delete'),
  ('exact','launchdarkly_toggle_flag','restricted','R4','secret',NULL,200,'#2295 integrations ld toggle'),
  ('exact','launchdarkly_create_flag','restricted','R4','secret',NULL,200,'#2295 integrations ld create'),
  ('exact','uptimerobot_create_monitor','restricted','R4','secret',NULL,200,'#2295 integrations monitor create'),
  ('exact','uptimerobot_set_monitor_status','restricted','R4','secret',NULL,200,'#2295 integrations monitor status'),
  ('exact','trigger_run_task','restricted','R4','secret',NULL,200,'#2295 integrations trigger run'),
  ('exact','pr_queue_re_rank','restricted','R4','secret',NULL,200,'#2295 integrations pr queue rerank'),
  ('exact','github_edit_issue','restricted','R4','secret',NULL,200,'#2295 integrations issue edit'),
  ('exact','github_close_issue','restricted','R4','secret',NULL,200,'#2295 integrations issue close')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

-- ============================================================================
-- 3. RLS enable (fail-closed — service_role ছাড়া কেউ লিখতে পারবে না)
-- ============================================================================
ALTER TABLE public.tool_capabilities ENABLE ROW LEVEL SECURITY;

CREATE POLICY tool_capabilities_service_role_all
    ON public.tool_capabilities AS PERMISSIVE FOR ALL TO service_role USING (true) WITH CHECK (true);

-- ============================================================================
-- 4. ২০২৬-১২-৩০ reclassification (existing DB-র জন্য idempotent UPDATE)
--    উপরের seed INSERT গুলো ON CONFLICT DO NOTHING — আগের DB-তে পুরনো
--    secret/R4 সারি রয়ে যেত। এই block re-run করলেই নতুন classification
--    কার্যকর হয় (fresh DB-তেও হার্মলেস)।
-- ============================================================================
UPDATE public.tool_capabilities
   SET risk_level = 'R1', data_class = 'internal',
       description = 'env var names+presence (no values)', updated_at = now()
 WHERE pattern_type = 'exact' AND pattern IN ('render_get_env_vars', 'render_get_env_var_keys');

UPDATE public.tool_capabilities
   SET risk_level = 'R2', data_class = 'internal', approval_required = true,
       description = 'render deploy (executor HITL gated)', updated_at = now()
 WHERE pattern_type = 'exact' AND pattern = 'action_render_deploy';

UPDATE public.tool_capabilities
   SET approval_required = true, updated_at = now()
 WHERE pattern_type = 'exact' AND pattern = 'github_delete_file';

INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('exact','infisical_audit_secrets','restricted','R1','internal',NULL,200,'secret inventory names/metadata (no values)'),
  ('exact','infisical_sync_status','restricted','R1','internal',NULL,200,'infisical sync status')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

-- বাংলা (২০২৬-১২-৩০ weapon round 2): নতুন exact rows existing DB-র জন্য +
-- env-set-এর approval_required=true (deploy UPDATE-এর একই প্যাটার্ন)।
INSERT INTO public.tool_capabilities (pattern_type, pattern, access, risk_level, data_class, required_scope, priority, description) VALUES
  ('exact','action_render_set_env_var','restricted','R2','internal',NULL,200,'render env var set (executor HITL gated, value never exposed)'),
  ('exact','github_branch_claims','safe','R0','internal',NULL,200,'branch claim visibility (read-only)'),
  ('exact','infisical_request_rotation','restricted','R1','internal',NULL,200,'secret rotation request (metadata only, admin HITL)'),
  ('exact','tool_policy_mining_report','restricted','R2','internal',NULL,200,'approval mining report (admin, read-only)')
ON CONFLICT (pattern_type, pattern) DO NOTHING;

UPDATE public.tool_capabilities
   SET risk_level = 'R2', data_class = 'internal', approval_required = true,
       description = 'render env var set (executor HITL gated, value never exposed)', updated_at = now()
 WHERE pattern_type = 'exact' AND pattern = 'action_render_set_env_var';
