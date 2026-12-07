"""reconcile mcp_clients with the tower registry contract (audit 2026-12-07)

পটভূমি (live ডেটাবেসে যাচাই করা drift):
------------------------------------
Tower-এর authoritative client registry চালাতে `MCP_CLIENT_REGISTRY_BACKEND=supabase`
সেট করলে `SupabaseClientRegistryStore` (infrastructure/mcp-control-plane/src/policy/
client-registry.store.ts) `public.mcp_clients`-এ upsert করে। কিন্তু লাইভ টেবিল
(`mcp_gw_0001`) আর `core/database/supabase/mcp_clients_registry.sql`-এর চুক্তি আলাদা:

  লাইভ (আগে)                          | চুক্তি (registry.sql)
  ----------------------------------- | ------------------------------------------
  `tenant_id NOT NULL` + FK mcp_tenants | nullable (registry rows tenant-less হতে পারে)
  `role`-এ কোনো CHECK নেই              | CHECK role IN (4-tier ladder)
  `status`-এ কোনো CHECK নেই            | CHECK status IN (pending/active/...)
  `token_prefix NOT NULL` (Python hub) | Tower আগে পাঠাত না → upsert 100% ব্যর্থ

এই migration টেবিলটা **rewrite/DELETE না করেই** contract-এ নিয়ে আসে:
  1. `tenant_id` nullable (Tower-এর রেকর্ড tenant ছাড়াও বৈধ; FK অক্ষত),
  2. `tool_profile` / `suspended_reason` / `rotated_at` additive,
  3. ৪-স্তর role ladder + fail-closed status CHECK (NOT VALID → VALIDATE),
  4. `token_hash` UNIQUE, tenant/status index।

`mcp_clients` এখন দুই লেখকের শেয়ার করা surface (Python hub + Tower store), তাই
কোনো identity/role silently backfill বা demote করা হয় না — অসঙ্গত data থাকলে
VALIDATE ধাপেই transaction ব্যর্থ হয়ে operator-কে দেখাবে (নীরব সংশোধন নয়)।

Revision ID: mcp_reg_0002
Revises: cust_dir_0001
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "mcp_reg_0002"
down_revision: str | Sequence[str] | None = "cust_dir_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE_LADDER = "('viewer', 'agent', 'admin', 'supremeadmin')"
CLIENT_STATUSES = "('pending', 'active', 'suspended', 'revoked', 'expired')"


def upgrade() -> None:
    # ── ১. tenant_id menjadi nullable (Tower registry rows) ──────────────────
    # FK `mcp_clients_tenant_id_fkey` অপরিবর্তিত থাকে — যেখানে tenant দেওয়া আছে
    # সেখানে reference integrity আগের মতোই যাচাই হয়।
    op.alter_column(
        "mcp_clients",
        "tenant_id",
        existing_type=sa.String(length=64),
        nullable=True,
    )

    # ── ২. additive columns: Tower registry-র optional fields ────────────────
    op.execute("ALTER TABLE public.mcp_clients ADD COLUMN IF NOT EXISTS tool_profile TEXT")
    op.execute("ALTER TABLE public.mcp_clients ADD COLUMN IF NOT EXISTS suspended_reason TEXT")
    op.execute(
        "ALTER TABLE public.mcp_clients ADD COLUMN IF NOT EXISTS rotated_at TIMESTAMPTZ"
    )

    # ── ৩. ৪-স্তর ladder + fail-closed status CHECK ──────────────────────────
    # NOT VALID দিয়ে যোগ করে পরে VALIDATE: পুরোনো অসঙ্গত row থাকলে এখানেই সৎভাবে
    # ব্যর্থ হবে (operator দেখবে) — কোনো silent coercion নয়।
    op.execute("ALTER TABLE public.mcp_clients DROP CONSTRAINT IF EXISTS mcp_clients_role_check")
    op.execute("ALTER TABLE public.mcp_clients DROP CONSTRAINT IF EXISTS mcp_clients_status_check")
    op.execute(
        f"""
        ALTER TABLE public.mcp_clients
            ADD CONSTRAINT mcp_clients_role_check
                CHECK (role IS NOT NULL AND role IN {ROLE_LADDER}) NOT VALID,
            ADD CONSTRAINT mcp_clients_status_check
                CHECK (status IS NOT NULL AND status IN {CLIENT_STATUSES}) NOT VALID
        """
    )
    op.execute("ALTER TABLE public.mcp_clients VALIDATE CONSTRAINT mcp_clients_role_check")
    op.execute("ALTER TABLE public.mcp_clients VALIDATE CONSTRAINT mcp_clients_status_check")

    # ── ৪. Tower store-এর lookup index গুলো ──────────────────────────────────
    op.execute(
        "CREATE INDEX IF NOT EXISTS mcp_clients_status_idx ON public.mcp_clients (status)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS mcp_clients_tenant_idx ON public.mcp_clients (tenant_id)"
    )

    # ── ৫. token_hash UNIQUE — two-writer surface, তাই duplicate abort করবে ──
    # (Python hub-এর `unique=True` + Tower-এর hash-resolve — দুই-ই একই গ্যারান্টি চায়।)
    op.execute(
        """
        DO $mcp_clients_token_hash_unique$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = 'public.mcp_clients'::regclass
                  AND contype = 'u'
                  AND conname = 'mcp_clients_token_hash_key'
            ) AND NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = 'public.mcp_clients'::regclass
                  AND conname = 'mcp_clients_token_hash_key'
            ) THEN
                ALTER TABLE public.mcp_clients
                    ADD CONSTRAINT mcp_clients_token_hash_key UNIQUE (token_hash);
            END IF;
        END
        $mcp_clients_token_hash_unique$;
        """
    )


def downgrade() -> None:
    """CHECK/index ফিরিয়ে নেয়; tenant_id আর NOT NULL করা হয় না।

    কারণ: Tower ও Python hub যুক্তভাবে tenant-less row লিখতে পারে। NOT NULL
    ফিরিয়ে আনলে সেই row-গুলো থাকলেই downgrade ব্যর্থ হবে — তাই এটি সচেতনভাবে
    one-way reconciliation, আর data হাতানো হয় না।
    """
    op.execute("ALTER TABLE public.mcp_clients DROP CONSTRAINT IF EXISTS mcp_clients_status_check")
    op.execute("ALTER TABLE public.mcp_clients DROP CONSTRAINT IF EXISTS mcp_clients_role_check")
    op.execute("DROP INDEX IF EXISTS public.mcp_clients_status_idx")
    op.execute("DROP INDEX IF EXISTS public.mcp_clients_tenant_idx")
