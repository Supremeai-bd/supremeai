-- TEMPLATE — আসল repo-তে নেওয়ার সময় এই ফাইলটাকে টাইমস্ট্যাম্প নামে rename করুন:
--   infra/supabase/migrations/<UTC YYYYMMDDHHMMSS>_agent_session_events.sql
-- (finops_settings migration-এর নামকরণ pattern অনুযায়ী)
-- তারপর Supabase migration হিসেবে চালান। এই TEMPLATE ফাইলটি সরাসরি চালাবেন না।

create table if not exists public.agent_session_events (
    id uuid primary key default gen_random_uuid(),
    session_id text not null,
    seq integer not null,
    type text not null,
    payload jsonb not null default '{}'::jsonb,
    parent_turn_id text,
    created_at timestamptz not null default now(),
    constraint uq_agent_session_events_session_seq unique (session_id, seq)
);

create index if not exists idx_agent_session_events_session_seq
    on public.agent_session_events (session_id, seq);

-- SupremeAI-এর বর্তমান মান অনুযায়ী সব public table-এ RLS চালু রাখা হয়
alter table public.agent_session_events enable row level security;
