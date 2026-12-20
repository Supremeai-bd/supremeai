-- Durable StateGraph checkpoints (issue #1796 ধাপ ১ — SupabaseGraphCheckpointer).
--
-- বাংলা মন্তব্য: core/runs/stategraph.py-র CompiledGraph এখন per-run শেষ
-- node-transition snapshot রাখে। আগে সেটা শুধু in-memory ছিল (#1789) — Render
-- restart হলে চলমান দীর্ঘ টাস্কের রেজিউম-স্টেট হারিয়ে যেত। এই table সেটা
-- durable করে: প্রতি run_id-তে সর্বশেষ snapshot (in-memory checkpointer-এর
-- single-row-per-run semantics হুবহু)।
--
-- Idempotent: CREATE TABLE IF NOT EXISTS — দ্বিতীয়বার চালালে no-op।
-- Admin-safe: শুধু নিজস্ব নতুন table; বিদ্যমান কোনো table/column ছোঁয় না।
-- Rollback: DROP TABLE IF EXISTS public.graph_checkpoints;
-- (চলমান রান না থাকলে ডেটা-লস শূন্য — snapshot শুধু resume ত্বরান্বিত করে,
-- না থাকলে run শুরু থেকেই চলে।)

CREATE TABLE IF NOT EXISTS public.graph_checkpoints (
    run_id     TEXT PRIMARY KEY,
    node       TEXT        NOT NULL,
    state      JSONB       NOT NULL,
    step_index INTEGER     NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- বাংলা: ভেতরের টার্মিনোলজি সহায়তা — বড় state-এ index-scan সস্তা রাখতে।
CREATE INDEX IF NOT EXISTS idx_graph_checkpoints_updated_at
    ON public.graph_checkpoints (updated_at DESC);

-- বাংলা: সিস্টেম-লেভেল internal table — client roles (anon/authenticated) এর
-- জন্য কোনো policy দেওয়া হয় না → RLS-এ deny-by-default; backend service
-- credentials (service_role) বাই-পাস করে লেখে, ঠিক অন্য internal table-এর মতো।
ALTER TABLE public.graph_checkpoints ENABLE ROW LEVEL SECURITY;
