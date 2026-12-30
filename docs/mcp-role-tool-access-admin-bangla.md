# MCP Tower — Role-wise Tool Access: Admin Runbook (DB থেকে, code ছাড়া)

_তারিখ: ২০২৬-১২-৩০ · উদ্দেশ্য: কোন role/client কোন tool চালাতে পারবে — সেটা admin
Supabase DB থেকে বদলাতে পারবে, প্রতবার code deploy লাগবে না।_

## তিনটি control plane (কোনটা দিয়ে কী বদলায়)

| টেবিল / উৎস | কী নিয়ন্ত্রণ করে | কোথায় প্রয়োগ হয় |
|---|---|---|
| `tool_capabilities` | প্রতি tool-এর classification: access (`safe`/`restricted`), risk (R0–R6), data_class (`public`/`internal`/`secret`), required_scope, approval_required | TS Tower (`mcp-access`): secret class = admin+; restricted = agent+ (scope থাকলে scope লাগে) |
| `tool_access_policy` | scope-ভিত্তিক grant: `scope_type` = role/client/profile, `scope_value`, `tool_name`, `effect` = allow/deny, `priority` | TS Tower + Python chat (tool_loop dynamic overlay) |
| Code seed (`tool-capabilities.ts` SEED_RULES / `mcp_policy_schema.json`) | DB না থাকলে fallback classification | দুই engine-ই generated (schema) / seed |

সব টেবিল Supabase-এ, RLS-এ **service_role ছাড়া লেখা যায় না** (fail-closed)।
DDL ও seed: `apps/core/database/supabase/control_plane_tool_capabilities.sql`,
`control_plane_dynamic_tools.sql`।

## Admin কীভাবে বদলায় (তিন পথ — যেকোনো একটা)

1. **Supabase dashboard / SQL** — `tool_access_policy`-তে সারি INSERT/UPDATE।
2. **Tower tool** — `tool_policy_set` (admin token লাগে): `tool_policy_list` দিয়ে দেখা,
   `tool_policy_clear` দিয়ে মোছা। Write-এ audit row + cache invalidate হয়।
3. **SQL migration ফাইল** — `control_plane_tool_capabilities.sql` re-run করলে seed
   আপডেট হয় (section 4-এর UPDATE block idempotent)।

**প্রভাব শুরু:** cache TTL **30 সেকেন্ড** (TS) / 15 সেকেন্ড (Python chat) — redeploy লাগে না।
`control_plane_health` টুল দিয়ে SSOT/cache অবস্থা দেখা যায়।

## সিদ্ধান্তের ক্রম (execution path)

1. Slot authorization (credential-bound session হলে) — **DB grant দিয়ে override হয় না**।
2. Static RBAC (`canAccessCapability`): secret class → admin+; restricted → agent+ (+scope)।
3. **DB allow-override** (২০২৬-১২-৩০ থেকে): static deny হলেও স্পষ্ট DB `allow`
   grant (client > role > profile, priority বেশি আগে) জিতবে — **শর্ত: rank ≥ 1 (agent+)**।
   viewer/public (rank 0) admin grant দিয়েও override পায় না। Admin-rank কলে
   TOTP step-up থাকলে DB grant step-up বাইপাস করতে পারে না।
4. DB deny grant — সবসময় আটকায় (static allow-এর উপরেও)।
5. Tool-ভিতরের executor/policy (R2+ HITL ইত্যাদি) — access পেলেও execution gate আলাদা।

Python chat (`tool_loop`)-এ একই overlay: deny → DENY; allow → ALLOW, **তবে R5/R6
কখনোই DB allow দিয়ে auto-allow নয়** (execute_python_code R5, delete-জাতীয় R6)।

## উদাহরণ SQL

```sql
-- agent role-কে একটি tool অনুমোদন (role scope)
INSERT INTO public.tool_access_policy (scope_type, scope_value, tool_name, effect, priority)
VALUES ('role', 'agent', 'github_create_pr', 'allow', 100)
ON CONFLICT (scope_type, scope_value, tool_name) DO UPDATE SET effect = EXCLUDED.effect, priority = EXCLUDED.priority;

-- নির্দিষ্ট client থেকে একটি tool নিষিদ্ধ (client scope, role-এর উপরে)
INSERT INTO public.tool_access_policy (scope_type, scope_value, tool_name, effect, priority)
VALUES ('client', '<client-id>', 'render_restart', 'deny', 100)
ON CONFLICT (scope_type, scope_value, tool_name) DO UPDATE SET effect = EXCLUDED.effect;

-- একটি tool-এর classification বদলানো (agent-খোলা internal)
UPDATE public.tool_capabilities
   SET data_class = 'internal', risk_level = 'R1', updated_at = now()
 WHERE pattern_type = 'exact' AND pattern = 'render_get_env_var_keys';
```

নামকরণ: TS tool রেজিস্টার্ড নাম dot-আকারে (`render.get_env_var_keys`), access layer-এ
underscore হয় (`render_get_env_var_keys`) — grants-এ **dot-আকার** ব্যবহার করো
(wrapper দুটোই normalized করে মেলায়; `tool_policy_set` dot অনুমোদন করে)।

## Agent-এ এখন যা খোলা (২০২৬-১২-৩০ থেকে)

- **Logs:** `render.get_logs`, `github.get_failed_logs`/`get_job_log`/`workflow_runs` (repo-scoped read) — agent+
- **Redeploy initiate:** `action.render_deploy` (confirm=true) — executor R2 HITL ছাড়া execute হয় না; chat bridge থেকে `deploy`/`merge`/`rollback` fragment block (chat-এ approval UI নেই — initiate Tower client থেকে, approve admin)
- **Secret presence (মান নয়):** `render.get_env_var_keys`/`get_env_vars` (নাম+hasValue), `infisical.audit_secrets`/`sync_status`/`verify_keys` — agent+; `infisical.get/set_secret`, `github_list_secrets` admin-only ✅
- **PR:** `github.create_pr`/`update_pr` agent-স্বায়ত্ত (R1); `github.merge_pr` শুধু admin HITL
- **Rollback:** `render.list_deploys` (R0) agent; `render.rollback` execute শুধু HITL approve-এর পর
- **Code চালানো:** `sandbox_execute` (R1 confined lane) chat-এ; raw `execute_python_code` R5

## Agent-এর tool discovery ("clear data")

`mcp_tower_catalog` → নাম/ডোমেইন/risk/summary (role অনুযায়ী visible সেট — DB deny
বাদ, DB allow-override-এ দৃশ্যমান); `mcp_tower_describe` → পূর্ণ parameter contract;
তারপর `mcp_tower_invoke`। Chat surface-এর নিজস্ব টুলগুলো spec-এ বর্ণনাসহ আছে
(`sandbox_execute`-এর সীমা description-তেই লেখা)।

## সতর্কতা

- DB allow দিয়ে **viewer-কে কিছুই দেওয়া যায় না** (কাঠামোগত) — দরকার হলে client-এর
  role-ই বদলাও (slot/registry)।
- Secret-class টুল agent-কে দিতে হলে দুই ধাপ: `tool_capabilities`-এ data_class
  internal + (চাইলে) grant। শুধু grant দিলে override কাজ করবে (rank≥1), কিন্তু
  catalog-এ classification secret-ই দেখাবে — পরিষ্কার রাখতে দুটোই করো।
- Python MCP servers (`tools/mcp`, `memory/mcp`) এখনো static policy ব্যবহার করে —
  DB grant সেখানে প্রযোজ্য নয় (ভবিষ্যৎ কাজ)।
