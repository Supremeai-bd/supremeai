-- ═══════════════════════════════════════════════════════════════════════════════
-- Add a name-only client in ONE statement (owner directive 2026-12-11)
-- ═══════════════════════════════════════════════════════════════════════════════
-- "same client name + role in the database is enough" — this is that statement.
--
-- RUN: Supabase Dashboard → SQL Editor (after core/database/supabase/mcp_clients_registry.sql
--      has been applied at least once).
--
-- WHAT THE TOWER NEEDS IN ORDER TO SEE IT (the hidden trap):
--   `MCP_CLIENT_REGISTRY_BACKEND=supabase` must be set on the Tower service.
--   Without it the Tower hydrates the Upstash-backed registry instead, the row
--   above is invisible, and the name answers 401 `simple_auth_unknown_name`
--   even though it is plainly in the table. render.yaml sets it now; confirm in
--   the service's Environment tab and check the boot log line:
--       [simple-auth] registry source = supabase:mcp_clients (clients=N)
--   `N` must be ≥ 1.
--
-- THEN CONNECT (no token, no key, no rotation):
--       https://supremeai-mcp-tower-live.onrender.com/mcp?client=demo-agent
--       https://supremeai-mcp-tower-live.onrender.com/mcp/demo-agent
--
-- Only `viewer` and `agent` are token-free. `admin`/`supremeadmin` always need a
-- credential or a current `x-mcp-totp` code (see PROVIDER_NEUTRAL_CONNECTIONS.md).

-- 1) The statement you actually need — change the name and the role only.
INSERT INTO public.mcp_clients (id, name, role, status, tenant_id, provider, protocol)
VALUES ('client_demo_agent', 'demo-agent', 'agent', 'active', 'tenant_default', 'unknown', 'streamable-http')
ON CONFLICT (id) DO UPDATE SET role = EXCLUDED.role, status = EXCLUDED.status, updated_at = now();

-- 2) Verify — the row must show up exactly once, ACTIVE.
SELECT id, name, role, status, tenant_id FROM public.mcp_clients WHERE name = 'demo-agent';

-- Notes:
--   * `id` must be unique and stable; `client_<something>` matches the convention
--     used by POST /clients. The name is what authenticates.
--   * `scopes` may stay empty/NULL — the role's canonical scopes apply
--     (`effectiveClientScopes`). Fill it only to NARROW a client.
--   * `token_hash` may stay NULL for viewer/agent rows; the Tower supplies a
--     per-row placeholder during hydration so the DB UNIQUE constraint holds.
--     A privileged row that must present a bearer credential still needs a real
--     token issued through POST /clients (the raw token is never stored).
--   * `tenant_id`: leave `tenant_default` unless this name belongs to another
--     tenant. NULL is tolerated (normalised to tenant_default), but explicit is
--     better — the owner's GET /clients lists per tenant.
