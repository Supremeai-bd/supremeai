-- বাংলা মন্তব্য: supabase_health টুলের জন্য read-only ডায়াগনস্টিক RPC (শুধু service_role কল করতে পারবে)
create or replace function public.db_health_diagnostics()
returns jsonb
language sql
security definer
set search_path = public, pg_catalog
as $$
  select jsonb_build_object(
    'largest_tables', coalesce((
      select jsonb_agg(t) from (
        select schemaname, relname as table_name,
               pg_size_pretty(pg_total_relation_size(relid)) as total_size,
               pg_total_relation_size(relid) as total_bytes,
               n_live_tup as row_estimate
        from pg_stat_user_tables
        order by pg_total_relation_size(relid) desc
        limit 15
      ) t
    ), '[]'::jsonb),
    'unused_indexes', coalesce((
      select jsonb_agg(i) from (
        select schemaname, relname as table_name, indexrelname as index_name,
               pg_size_pretty(pg_relation_size(indexrelid)) as index_size,
               idx_scan
        from pg_stat_user_indexes
        where idx_scan = 0
        order by pg_relation_size(indexrelid) desc
        limit 15
      ) i
    ), '[]'::jsonb),
    'dead_tuples', coalesce((
      select jsonb_agg(d) from (
        select schemaname, relname as table_name, n_live_tup, n_dead_tup, last_autovacuum
        from pg_stat_user_tables
        where n_dead_tup > 0
        order by n_dead_tup desc
        limit 15
      ) d
    ), '[]'::jsonb),
    'rls_disabled_tables', coalesce((
      select jsonb_agg(r) from (
        select schemaname, tablename
        from pg_tables
        where schemaname = 'public' and rowsecurity = false
        order by tablename
      ) r
    ), '[]'::jsonb),
    'long_running_queries', coalesce((
      select jsonb_agg(q) from (
        select pid, state, wait_event_type,
               extract(epoch from (now() - query_start))::int as duration_sec,
               left(query, 120) as query_preview
        from pg_stat_activity
        where state <> 'idle' and query_start is not null
          and now() - query_start > interval '5 seconds'
        order by query_start asc
        limit 10
      ) q
    ), '[]'::jsonb),
    'cache_hit_ratio', (
      select round(
        sum(heap_blks_hit)::numeric / nullif(sum(heap_blks_hit) + sum(heap_blks_read), 0) * 100,
        2
      )
      from pg_statio_user_tables
    )
  );
$$;

revoke all on function public.db_health_diagnostics() from public, anon, authenticated;
grant execute on function public.db_health_diagnostics() to service_role;
