-- Architecture SSOT — A-to-Z durable map (issue #3170 Phase 1: Supabase-durable core).
--
-- বাংলা মন্তব্য: পুরো প্রোজেক্টের আর্কিটেকচার-ম্যাপের Durable SSOT এখন এই টেবিল —
-- sync ইঞ্জিন (ops/architecture/ssot_sync.py) বিদ্যমান guardian-গ্রাফ থেকে (স্বয়ংক্রিয়,
-- হাতে-লেখা নয়) module/linkage সারি এখানে upsert করে; Redis শুধু ফাস্ট রিড-ক্যাশ।
-- **স্তর-বিভাজন (issue-ডিজাইন হুবহু):**
--   * sync-কলাম (module_id..links_out_count, synced_at) — ইঞ্জিন লেখে, merge-upsert।
--   * admin-কলাম (status, approved_by, approved_at, note) — sync **কখনো ছোঁয় না**;
--     Approve/Request-change কেবল Admin Dashboard পথে (Phase 3) — অনুমোদন
--     পুনঃsync-এ হারায় না (upsert merge শুধু পাঠানো কলামগুলোই বদলায়)।
--
-- Idempotent: CREATE TABLE IF NOT EXISTS — দ্বিতীয়বার চালালে no-op।
-- Admin-safe: শুধু নিজস্ব নতুন টেবিল; বিদ্যমান কোনো টেবিল/কলাম ছোঁয় না।
-- Rollback:
--   DROP TABLE IF EXISTS public.architecture_ssot_history;
--   DROP TABLE IF EXISTS public.architecture_ssot;

CREATE TABLE IF NOT EXISTS public.architecture_ssot (
    module_id       TEXT PRIMARY KEY,              -- বাংলা: dotted গ্রাফ-নোড (যেমন ops.ci.owner_approval)
    area            TEXT        NOT NULL,           -- বাংলা: শিকারি-গ্রুপ (যেমন ops.ci / apps.core)
    entrypoint      BOOLEAN     NOT NULL DEFAULT FALSE,
    in_cycle        BOOLEAN     NOT NULL DEFAULT FALSE,  -- বাংলা: circular-dependency সদস্য (known_cycles)
    reachable       BOOLEAN     NOT NULL DEFAULT TRUE,
    links_out       JSONB       NOT NULL DEFAULT '[]'::jsonb, -- বাংলা: adjacency (cap-করা তালিকা)
    links_out_count INTEGER     NOT NULL DEFAULT 0,
    -- ── admin-কলাম (sync অছোঁয়া; Phase-3 ড্যাশবোর্ড-একচ্ছত্র) ──
    status          TEXT        NOT NULL DEFAULT 'unapproved'
                    CHECK (status IN ('unapproved', 'approved')),
    approved_by     TEXT,
    approved_at     TIMESTAMPTZ,
    note            TEXT,
    synced_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- বাংলা: ড্যাশবোর্ড ফিল্টার — অনুমোদিত বনাম অমোমোদিত এক স্ক্যানে।
CREATE INDEX IF NOT EXISTS idx_architecture_ssot_status
    ON public.architecture_ssot (status);

-- বাংলা: অডিট-লেজার — sync ব্যাচ-সারাংশ + ভবিষ্যৎ অ্যাপ্রুভাল-ক্রিয়া (Phase 3)
-- একই টেবিলে; actor অনুযায়ী পাঠ করা যায়।
CREATE TABLE IF NOT EXISTS public.architecture_ssot_history (
    id        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    module_id TEXT        NOT NULL,
    action    TEXT        NOT NULL,   -- বাংলা: sync | approve | request_change | ...
    actor     TEXT        NOT NULL,   -- বাংলা: ssot_sync | <admin-login> | dashboard
    payload   JSONB       NOT NULL DEFAULT '{}'::jsonb,
    at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_architecture_ssot_history_module
    ON public.architecture_ssot_history (module_id, at DESC);

-- বাংলা: সিস্টেম-লেভেল internal টেবিল — client roles (anon/authenticated)-এর
-- জন্য কোনো policy নেই → RLS deny-by-default; service_role বাই-পাস করে লেখে/পড়ে,
-- ঠিক অন্য internal টেবিলের (graph_checkpoints-প্যাটার্ন) মতো।
ALTER TABLE public.architecture_ssot ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.architecture_ssot_history ENABLE ROW LEVEL SECURITY;
