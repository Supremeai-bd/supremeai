-- Tower role_scopes SSOT (owner rule 2026-12-27): per-role default scopes DB-first.
-- effectiveClientScopes chain: client row scopes (non-empty) -> this table -> code defaults.
-- Tower reads via service-role PostgREST (bypasses RLS); RLS enabled with no
-- anon/authenticated policy = closed by default.
create table if not exists public.role_scopes (
  role text primary key,
  scopes jsonb not null default '[]'::jsonb,
  updated_at timestamptz not null default now()
);

alter table public.role_scopes enable row level security;

insert into public.role_scopes (role, scopes) values
  ('viewer', '["health:read","system:read","audit:read"]'::jsonb),
  ('restricted_viewer', '["health:read","system:read","audit:read","repos:satellite:read"]'::jsonb),
  ('repo_viewer', '["health:read","system:read","audit:read","repos:satellite:read","repos:all:read"]'::jsonb),
  ('agent', '["health:read","system:read","audit:read","repos:satellite:read","repos:all:read","tools:execute","approvals:request"]'::jsonb),
  ('admin', '["*"]'::jsonb),
  ('supremeadmin', '["*"]'::jsonb)
on conflict (role) do nothing;
