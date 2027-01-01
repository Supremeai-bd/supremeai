-- Seed: single-rule agent tool set (2026-12-30 consolidation)
-- Canonical rule: client name match (active mcp_clients row) -> entry;
-- DB tool_access_policy grant (client > role > profile) -> tool access.
-- tool_name canonical form = wire name (underscores).
-- Idempotent: safe to re-run. Applied to prod 2026-12-30 via connector;
-- this file is the repo copy for fresh environments / audit.

INSERT INTO public.tool_access_policy (scope_type, scope_value, tool_name, effect, priority) VALUES
  ('role','agent','action_render_deploy','allow',100),
  ('role','agent','action_render_set_env_var','allow',100),
  ('role','agent','github_delete_file','allow',100),
  ('role','agent','github_branch_claims','allow',100),
  ('role','agent','github_update_pr','allow',100),
  ('role','agent','github_rerun_workflow','allow',100),
  ('role','agent','render_rollback','allow',100),
  ('role','agent','render_list_deploys','allow',100),
  ('role','agent','render_get_env_var_keys','allow',100),
  ('role','agent','render_get_env_vars','allow',100),
  ('role','agent','infisical_audit_secrets','allow',100),
  ('role','agent','infisical_sync_status','allow',100),
  ('role','agent','infisical_request_rotation','allow',100),
  ('role','agent','approval_request','allow',100),
  ('role','agent','check_system_health','allow',100),
  ('role','agent','file_read','allow',100),
  ('role','agent','file_write','allow',100),
  ('role','agent','mcp_tower_catalog','allow',100),
  ('role','agent','mcp_tower_describe','allow',100),
  ('role','agent','mcp_tower_invoke','allow',100),
  ('role','agent','memory_store','allow',100),
  ('role','agent','sandbox_execute','allow',100),
  ('role','agent','search_database','allow',100),
  ('role','agent','supabase_query','allow',100),
  ('role','agent','task_create','allow',100),
  ('role','agent','task_update','allow',100),
  ('role','agent','web_fetch','allow',100),
  -- 2027-01-02 (#3275 follow-up): offloaded-run archived log tools — already granted in prod;
  -- seed rows keep fresh environments in parity (read-only tools).
  ('role','agent','github_list_artifacts','allow',100),
  ('role','agent','github_read_artifact','allow',100)
ON CONFLICT (scope_type, scope_value, tool_name)
  DO UPDATE SET effect=EXCLUDED.effect, priority=EXCLUDED.priority, updated_at=now();

-- Cleanup of pre-consolidation duplicates / removed tool:
-- dot-form rows (canonical = underscore), spaced duplicate, capability_lanes_list.
DELETE FROM public.tool_access_policy
WHERE scope_type='role' AND scope_value='agent'
  AND (tool_name LIKE '%.%' OR tool_name='Model Trainer' OR tool_name='capability_lanes_list');
