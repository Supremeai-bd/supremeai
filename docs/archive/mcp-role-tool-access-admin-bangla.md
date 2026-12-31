# MCP Tower — একটাই Rule: Client Name + Role Tool Set (DB)

_তারিখ: ২০২৬-১২-৩০ (single-rule consolidation) · আগের তিন-plane মডেল বাতিল।_
_সহজ নিয়ম: **নাম মিললে ঢুকবে, role-এর tool-set-এ থাকলে চালাবে।**_

## নিয়ম (মাত্র দুই ধাপ)

1. **Entry — client name match:** `?client=<name>` / `/mcp/<name>` দিয়ে আসা
   নামটি Supabase `mcp_clients`-এ ACTIVE row-এর `name`-এর সাথে মিললেই session
   তৈরি হয় (role = ওই row-এর role)। Bearer credential / slot token-ও একই
   পরিচয় যাচাই করে। **Match না হলে কোনো access নেই** — 401, silent viewer
   fallback নেই, auto-register/guest row তৈরি হয় না।
   (admin/supremeadmin row-তে নামের সাথে email+password লাগে — আগের owner
   সিদ্ধান্ত ২০২৬-১২-১৫ অপরিবর্তিত।)
2. **Tool access — role-এর tool set:** session পাওয়ার পর কোন tool চলবে তা
   ঠিক করে একটাই টেবিল: `public.tool_access_policy`
   (`scope_type` = client/role/profile, `tool_name` = wire নাম underscore আকারে,
   `effect` = allow/deny)। Precedence: **client > role > profile** (একই scope-এ
   priority বেশি আগে)। Grant row না থাকলে = **deny**।
   admin/supremeadmin role-এর tool set = সব টুল (explicit deny row থাকলে সেটাই জিতবে)।

Payload/size-এও একই নীতি: বড় content (>256KB) = content-hash-bound HITL একটাই
gate; approval-এর পর যেকোনো আকার publish হয় (≤1MB Contents API, >1MB Git
blob/tree flow) — size দিয়ে hard refusal নেই। Transport/dispatch safety cap
8MiB (env `MCP_TOOL_PAYLOAD_MAX_BYTES`) infra সীমা হিসেবে থাকে।

Executor-এর R-level HITL (R2+ approval) authorization নয় — execution safety
(plan doctrine: initiate ≠ execute)। Repo/branch governance (main/master ব্লক,
secret-shape HITL) tool-ভিতরের target guard, role rule নয়।

## Admin কীভাবে বদলায় (dashboard/DB — code deploy লাগবে না)

1. Supabase dashboard/SQL: `mcp_clients`-এ client row (name + role), আর
   `tool_access_policy`-তে role/client অনুযায়ী allow/deny row।
2. Tower tool: `tool_policy_list` / `tool_policy_set` / `tool_policy_clear`
   (admin token) + `tool_policy_mining_report` (read-only প্রস্তাব)।
3. Seed ফাইল re-run: `control_plane_tool_access_seed.sql` (agent tool-set),
   `control_plane_tool_capabilities.sql` (classification metadata — catalog-এ
   risk দেখানোর জন্য, gate নয়)।

প্রভাব: grant cache TTL **≤30s** (TS) / ~15s (Python)। নতুন client password ছাড়া
নাম দিয়েই ঢুকবে (viewer/agent) — তাই নামটা গোপন রাখা/role সঠিক রাখা admin-এর দায়িত্ব।
`control_plane_health` টুলে SSOT/cache অবস্থা দেখা যায়।

## সরানো হয়েছে (hard-remove, 2026-12-30)

- `role_scopes` টেবিল prime + session scope gating (`requiredScope`) — আর কোনো
  tool scope দিয়ে gate হয় না; টেবিল DB-তে থাকলেও code পড়ে না।
- Static classification RBAC (`canAccessCapability` secret/restricted deny) —
  classification এখন শুধু catalog metadata (`tool_capabilities`, DB-সিঙ্কড)।
- Capability-lanes (role → lane আলাদা mapping + `capability_lanes_list` টুল)।
- Auto-register guest সৃষ্টি (`auto-register` মডিউল, `guest_*`/`named_*` row) —
  dashboard-এ নেই মানে Tower-এ নেই।
- GitHub handler-এর repo-read scope check।
- DB duplicate grant: dot-form (`github.create_pr`) + spaced (`Model Trainer`)
  rows মুছে canonical underscore wire নাম একটাই রাখা হয়েছে;
  `capability_lanes_list` grant-ও মুছে দেওয়া হয়েছে।

## উদাহরণ SQL

```sql
-- agent role-কে একটি tool অনুমোদন
INSERT INTO public.tool_access_policy (scope_type, scope_value, tool_name, effect, priority)
VALUES ('role', 'agent', 'github_create_pr', 'allow', 100)
ON CONFLICT (scope_type, scope_value, tool_name) DO UPDATE SET effect = EXCLUDED.effect, priority = EXCLUDED.priority;

-- নির্দিষ্ট client থেকে একটি tool সরানো (client scope, role-এর উপরে)
INSERT INTO public.tool_access_policy (scope_type, scope_value, tool_name, effect, priority)
VALUES ('client', '<client-id>', 'render_restart', 'deny', 100)
ON CONFLICT (scope_type, scope_value, tool_name) DO UPDATE SET effect = EXCLUDED.effect;
```

Tool নাম: wire form underscore (`github_create_pr`)। Dot form (`github.create_pr`)
দিলেও code normalize করে একই ধরে — তবু underscore-ই canonical লিখো।

## যাচাই (2026-12-30 prod DB)

- `client_arena_1` (arena-1) ও `client_arena_2` (arena-2): দুজনেরই role=`agent`,
  status=`active` — একই role grant সবার জন্য প্রযোজ্য, দুজনেই সমান।
- `tool_access_policy`: agent allow মোট 146 row (27টি যোগ: deploy/env-set/
  delete_file/branch_claims/update_pr/rerun/rollback/env-keys/infisical-reads +
  chat governed ALLOW tools); dot/spaced/lane duplicate 0।
- `tool_capabilities`: 95 row code seed-এর সাথে sync (deploy আগের stale
  secret/R4 থেকে internal/R2 হয়েছে)।

## সতর্কতা

- Grant না থাকলে deny — নতুন tool যোগ হলে dashboard/DB-তে role grant দিতে হবে,
  নাহলে agent দেখবে না (fail-closed, ইচ্ছাকৃত)।
- DB পৌঁছানো না গেলে: adminish role ছাড়া সব deny (fail-closed)।
- Python chat/MCP servers একই `tool_access_policy` পড়ে (একই নিয়ম, R5/R6 ফ্লোর অপরিবর্তিত)।
