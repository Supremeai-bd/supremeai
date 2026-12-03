-- ═══════════════════════════════════════════════════════════════════════════════
-- SupremeAI — Supabase `mcp_clients` registry setup (#1135 ফেজ P1/P2, idempotent)
-- ═══════════════════════════════════════════════════════════════════════════════
-- #1135: client identity/role-এর একক authoritative DB source of truth। Tower-এর
-- SupabaseClientRegistryStore (infrastructure/mcp-control-plane/src/policy/
-- client-registry.store.ts — MCP_CLIENT_REGISTRY_BACKEND=supabase) এই টেবিলেই
-- registry snapshot upsert (on_conflict=id) ও hydration করে।
--
-- RUN: Supabase Dashboard → SQL Editor (whole file, once per env; re-runs are
--      no-ops)  — or —  psql "$SUPABASE_DATABASE_URL" -f <this file>
--
-- নিরাপত্তা-সীমারেখা (ইস্যুর দাবি অনুযায়ী):
--   * RLS চালু + শূন্য policy = service_role-only — Tower-অভ্যন্তরীণ সব টেবিলের
--     মতোই (learning_gate.ts-এর tower_agent_learnings প্যাটার্ন)। anon/public
--     key কোনো রো পড়তে বা লিখতে পারবে না; client name জানা কখনো privilege নয়।
--   * শুধু token_hash (SHA-256 digest) সংরক্ষিত — কাঁচা token কখনো DB-তে নয়।
--   * role CHECK: viewer/agent/admin/supremeadmin; status CHECK: #48-এর
--     fail-closed সেট (pending/active/suspended/revoked/expired)।
--   * admin/supremeadmin প্রিভিলেজ ব্যবহারের জন্য আলাদা TOTP step-up বাধ্যতামূলক
--     (src/policy/step_up.ts) — DB-তে role থাকাই যথেষ্ট নয়।

CREATE TABLE IF NOT EXISTS public.mcp_clients (
    id               TEXT PRIMARY KEY,
    tenant_id        TEXT,
    name             TEXT NOT NULL,
    provider         TEXT NOT NULL DEFAULT '',
    protocol         TEXT NOT NULL DEFAULT '',
    role             TEXT NOT NULL DEFAULT 'viewer'
                     CHECK (role IN ('viewer', 'agent', 'admin', 'supremeadmin')),
    scopes           JSONB NOT NULL DEFAULT '[]'::jsonb,
    tool_profile     TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at       TIMESTAMPTZ,
    last_seen_at     TIMESTAMPTZ,
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'active', 'suspended', 'revoked', 'expired')),
    suspended_reason TEXT,
    rotated_at       TIMESTAMPTZ,
    token_hash       TEXT NOT NULL
);

COMMENT ON TABLE public.mcp_clients IS
  '#1135: authoritative client identity/role registry (service_role-only via RLS).';

-- হাইড্রেশন পাঠ (loadAsync): status-অনুযায়ী ফিল্টার + রিসলভ অর্ডার।
CREATE INDEX IF NOT EXISTS mcp_clients_status_idx ON public.mcp_clients (status);
CREATE INDEX IF NOT EXISTS mcp_clients_tenant_idx ON public.mcp_clients (tenant_id);

-- RLS: চালু + শূন্য policy = কেবল service_role (fail-closed; ইচ্ছাকৃত)।
ALTER TABLE public.mcp_clients ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.mcp_clients FORCE ROW LEVEL SECURITY;
