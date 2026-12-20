-- ═══════════════════════════════════════════════════════════════════════════════
-- SupremeAI — Supabase `mcp_clients` registry setup (#1135 ফেজ P1/P2, idempotent)
-- ═══════════════════════════════════════════════════════════════════════════════
-- #1135: client identity/role-এর একক authoritative DB source of truth। Tower-এর
-- SupabaseClientRegistryStore (infrastructure/mcp-control-plane/src/policy/
-- client-registry.store.ts — MCP_CLIENT_REGISTRY_BACKEND=supabase) এই টেবিলেই
-- registry snapshot upsert (on_conflict=id) ও hydration করে।
--
-- RUN: Supabase Dashboard → SQL Editor (whole file, once per env; re-runs are
--      safe reconciliation) — or — psql -v ON_ERROR_STOP=1 "$SUPABASE_DATABASE_URL" -f <this file>
--
-- নিরাপত্তা-সীমারেখা (ইস্যুর দাবি অনুযায়ী):
--   * RLS + শূন্য policy + table privilege revoke = service_role-only; RLS একা
--     TRUNCATE আটকায় না। Tower-অভ্যন্তরীণ সব টেবিলের
--     মতোই (learning_gate.ts-এর tower_agent_learnings প্যাটার্ন)। anon/public
--     key কোনো রো পড়তে বা লিখতে পারবে না; client name জানা কখনো privilege নয়।
--   * শুধু token_hash (SHA-256 digest) সংরক্ষিত — কাঁচা token কখনো DB-তে নয়।
--   * role CHECK: viewer/agent/admin/supremeadmin; status CHECK: #48-এর
--     fail-closed সেট (pending/active/suspended/revoked/expired)।
--   * admin/supremeadmin প্রিভিলেজ ব্যবহারের জন্য আলাদা TOTP step-up বাধ্যতামূলক
--     (src/policy/step_up.ts) — DB-তে role থাকাই যথেষ্ট নয়।

-- বাংলা (#1135): validation ব্যর্থ হলে DDL/grants-সহ পুরো migration rollback;
-- কোনো identity/role backfill বা নীরব demotion নয়। কেবল অনুমোদিত operator চালাবেন।
BEGIN;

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

-- বাংলা: CREATE IF NOT EXISTS পুরোনো table বদলায় না; store-এর optional fields
-- additive রাখলে আগের token_hash UNIQUE / tenant FK ও অজানা columns অক্ষত থাকে।
ALTER TABLE public.mcp_clients
    ADD COLUMN IF NOT EXISTS tool_profile TEXT,
    ADD COLUMN IF NOT EXISTS suspended_reason TEXT,
    ADD COLUMN IF NOT EXISTS rotated_at TIMESTAMPTZ;

-- বাংলা: একই নামের stale constraint-ও canonical হয়; existing invalid/null role
-- থাকলে VALIDATE ব্যর্থ হয়ে transaction rollback হয় — data rewrite নয়।
ALTER TABLE public.mcp_clients
    DROP CONSTRAINT IF EXISTS mcp_clients_role_check,
    DROP CONSTRAINT IF EXISTS mcp_clients_status_check;
ALTER TABLE public.mcp_clients
    ADD CONSTRAINT mcp_clients_role_check
        CHECK (role IS NOT NULL AND role IN ('viewer', 'agent', 'admin', 'supremeadmin')) NOT VALID,
    ADD CONSTRAINT mcp_clients_status_check
        CHECK (status IS NOT NULL AND status IN ('pending', 'active', 'suspended', 'revoked', 'expired')) NOT VALID;
ALTER TABLE public.mcp_clients VALIDATE CONSTRAINT mcp_clients_role_check;
ALTER TABLE public.mcp_clients VALIDATE CONSTRAINT mcp_clients_status_check;

COMMENT ON TABLE public.mcp_clients IS
  '#1135: authoritative client identity/role registry (service_role-only via RLS).';

-- হাইড্রেশন পাঠ (loadAsync): status-অনুযায়ী ফিল্টার + রিসলভ অর্ডার।
CREATE INDEX IF NOT EXISTS mcp_clients_status_idx ON public.mcp_clients (status);
CREATE INDEX IF NOT EXISTS mcp_clients_tenant_idx ON public.mcp_clients (tenant_id);

-- RLS: চালু + শূন্য policy = কেবল service_role (fail-closed; ইচ্ছাকৃত)।
ALTER TABLE public.mcp_clients ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.mcp_clients FORCE ROW LEVEL SECURITY;

-- বাংলা: পুরোনো policy নিজে মুছে নতুন access semantics চাপানো নয়; operator
-- review ছাড়া permissive policy নিয়ে service-only success দাবি করাও নয়।
DO $registry_policy_guard$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'mcp_clients'
    ) THEN
        RAISE EXCEPTION 'mcp_clients policies require explicit operator review before service-only migration';
    END IF;
END
$registry_policy_guard$;

-- বাংলা: default Supabase grants-এ TRUNCATE থাকতে পারে, যা RLS bypass করে।
-- privileged service client-এরও প্রয়োজন শুধু hydration/upsert/revocation DML।
REVOKE ALL PRIVILEGES ON TABLE public.mcp_clients FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.mcp_clients TO service_role;

COMMIT;
