# MCP Tower name-only auth — hidden-trap audit (2026-12-11)

Target: `https://supremeai-mcp-tower-live.onrender.com` + client name (`/mcp?client=<name>`,
`/mcp/<name>`). Branches: `arena/c595f00b-supremeai` (PR #2160).

কীভাবে যাচাই করা হয়েছে: লাইভ Render-এ sandbox থেকে egress নেই (`curl` exit 35), তাই
**আসল কোড লোকালি চালিয়ে replay** করা হয়েছে — একই `render.yaml` env, একই Supabase/Upstash
store path, একই DDL, আসল MCP SDK client দিয়ে (`initialize` → `tools/list` → `tools/call`)।

---

## TL;DR — অকেজো করার কারণ ছিল ৫টি, সবগুলো এখন বন্ধ

| # | লুকানো ফাঁদ | আগে কী হতো | এখন |
|---|---|---|---|
| **P0** | `render.yaml`-এ `MCP_CLIENT_REGISTRY_BACKEND` ছিল না → Tower **Upstash** থেকে নাম পড়ত, **Supabase `mcp_clients`** থেকে নয় | DB-তে row থাকা সত্ত্বেও `401 simple_auth_unknown_name` | `render.yaml`-এ `MCP_CLIENT_REGISTRY_BACKEND=supabase` + বুট লগে `[simple-auth] registry source = ...` |
| **P0** | **একটি** হাতে-insert করা row-তে `provider`/`protocol`/`token_hash` NULL থাকলেই **পুরো registry reject** | সব নাম একসাথে "unknown" | অসম্পূর্ণ column-tolerant hydration; শুধু অচেনা id/name বাদ যায় |
| **P1** | `tenant_id` NULL row authenticates, কিন্তু `/clients`-এ **দেখাই যেত না** | নিজের নাম নিজে active করতে পারতেন না | `normaliseTenant()` → `tenant_default` |
| **P1** | `scopes: []` কখনো `?? default` fallback পেত না (`[]` nullish নয়) | name-only agent-এর **সব scoped tool denied** | `effectiveClientScopes()` — দুই door-এ একই নিয়ম |
| **P1** | privileged credential door-এ `scopes: []` | একই ভুল, অন্য পথে | Path A-ও `effectiveClientScopes` |
| **P1** | `/mcp/<name>` ছিল `slot_`-only + credential বাধ্যতামূলক | সহজ URL-টি অকেজো, `?client=` লাগত | `/mcp/<name>` ≡ `?client=<name>` (একই resolver) |
| **P1** | নতুন row `pending`; `/clients` আবার `MCP_ADMIN_KEY` ছাড়া 503 | TOTP-only owner কিছুই create করতে পারতেন না | `x-mcp-totp` step-up = admin gate credential (verified) |

মাত্রা: **P0 = ফিচারটি সম্পূর্ণ অকেজো করে**, P1 = আংশিক/নীরব ব্যর্থতা, P2 = বিভ্রান্তি।

---

## ১. P0 — ভুল database থেকে নাম পড়া (আসল কারণ)

`src/policy/client-registry.store.ts:492` — backend না বললে default `upstash`.
Supabase-এর `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY` থাকা মানেই Supabase store
select হয় **না**। ফলে:

```
Owner: INSERT INTO public.mcp_clients (name, role, status) VALUES ('demo-agent','agent','active');
Tower: GET /mcp?client=demo-agent  →  401 simple_auth_unknown_name
```

**লোকাল replay-তে প্রমাণিত:** `MCP_CLIENT_REGISTRY_BACKEND` ছাড়া বুট করলে
`[client-registry] backend=upstash-chain clients=0`, আর Supabase creds ছাড়া backend=supabase
দিলে `hydration failed: Supabase account is not configured/available`।

**ফিক্স**
1. `render.yaml` → `MCP_CLIENT_REGISTRY_BACKEND: supabase` (স্থায়ী, env var মনে রাখতে হবে না)।
2. বুটে এক লাইন সত্য বলা হয়, আর **ভুল store হলে সতর্কবার্তা**:
   ```
   [simple-auth] registry source = upstash-chain (clients=0)
   [simple-auth] ⚠️  name-only auth reads the UPSTASH registry, NOT Supabase mcp_clients …
   ```
3. `registrySourceReport()` — unit test-এ pinned (৩ কেস: upstash / supabase / local file)।

## ২. P0 — একটি নোংরা row পুরো registry reject করত

`rowToRecord()` সব column-এ non-empty string চাইত। হাতে insert করা row-তে
`provider`, `protocol`, `token_hash`, `created_at` প্রায়ই NULL — ফলে:

```
[client-registry] supabase hydration failed (invalid client registry field: provider)
→ Client registry store unverifiable → clients=0 → সব নাম 401
```

**নতুন দুই-স্তরের চুক্তি (fail-closed যেখানে দরকার সেখানেই):**

| column | আচরণ |
|---|---|
| `id`, `name` | non-empty string না হলে row **বাদ** (address করা যায় না) |
| `role` | অচেনা/ভুল → **`pending` quarantine**, কখনোই উপরে coerce নয় |
| `status` | অচেনা → `pending` |
| `provider` | NULL → `"unknown"` (শুধু dashboard label) |
| `protocol` | NULL → `streamable-http` |
| `scopes` | NULL → `[]` → role-এর canonical set |
| `token_hash` | NULL → per-row placeholder (DB UNIQUE ভাঙে না) |
| `created_at`/`updated_at` | NULL → hydration সময় stamp |
| `tenant_id` | NULL → `tenant_default` (normalise) |

`scopes: [42]` বা `role: {admin:true}` — এই ধরনের **type** ভুল এখনো পুরো table reject করে
(নীরব coercion নিষিদ্ধ), তবে `role: "aget"` (typo) শুধু ওই row-কে `pending` করে।

পেজিনেশনও ঠিক করা হয়েছে: completeness **raw page** ধরে মাপা হয়, kept-row নয় — নইলে
dropped row শেষ পেজ ছোট দেখিয়ে truncated registry চুপচাপ গ্রহণ করত।

**রিগ্রেশন টেস্ট:** `test_client_registry_supabase_store.ts` — 30 passed, 0 failed
(নতুন: owner row usable / role quarantine / unaddressable drop / malformed type reject)।

## ৩. P1 — `tenant_id` NULL মানে নিজের row নিজে দেখতে না পাওয়া

`listClients("tenant_default")` NULL-tenant row বাদ দিত → `GET /clients` ফাঁকা,
`unified.status`-এ `0 of 1`, তাই `PATCH /clients/<id> {"status":"active"}` করার পথই ছিল না।
এখন hydration-এ `normaliseTenant()`; session-এও `tenantId` আর কখনো `undefined` হয় না
(`slot-verification.ts`, `http_server.ts` ×2, `gemini_routes.ts`)।

## ৪. P1 — `scopes: []` ফাঁদ (দুই দিক থেকেই ছিল)

`client?.scopes ?? defaultClientScopes(role)` — `[]` nullish নয়, তাই fallback কখনো চলত না।
হাতে-লেখা row (scopes ছাড়া) তাই viewer/agent হয়েও **প্রতিটি scoped tool-এ `Forbidden`** পেত।
নিয়ম এখন এক জায়গায়: `src/policy/client-scopes.ts` → `effectiveClientScopes()` —
non-empty scopes জেতে, নাহলে role-এর canonical set। Path A (credential) ও Path B (name-only)
দুই door-এই একই নিয়ম।

## ৫. P1 — `/mcp/<name>` আর credential-এর বাধ্যবাধকতা

আগে `/mcp/<name>` শুধু `slot_<name>` মেনে নিত এবং Bearer দাবি করত → "base URL + name" অকেজো।
এখন `src/http/named_agent_path.ts`:
* `?client=<name>`, `/mcp/<name>`, `/agents/<name>/sse` — **একই** `resolveSlotSession` নিয়ম;
* typo → `404 simple_auth_unknown_name`, inactive → `401`, admin নামে → `403`;
* `/agents/` normalization-এর **পরে** `req.url`-এ `client=` বসে (নইলে সেই path 404 হতো)।

লাইভ replay (আসল SDK client, লোকাল dist build):

```
/mcp/demo-agent        → 200  initialize OK
/mcp/read-only-viewer  → 200  initialize OK
/mcp?client=demo-agent → 200
/mcp/boss              → 403  simple_auth_credential_required
/mcp/nope-not-there    → 404  simple_auth_unknown_name
GET /sse?client=demo-agent      → event: endpoint …
GET /agents/demo-agent/sse      → event: endpoint …
demo-agent:        tools=200  CALL OK: status
read-only-viewer:  tools=16   CALL OK: status
```

## ৬. P1 — provisioning-এর দরজা বন্ধ ছিল

`POST /clients` production-এ `MCP_API_KEY`/`MCP_ADMIN_KEY` ছাড়া 503, আর row হয় `pending`।
owner-এর কাছে শুধু TOTP secret — তাই নাম তৈরির কোনো উপায়ই ছিল না।
এখন: `x-mcp-totp: <fresh 6-digit>` (অথবা `x-mcp-step-up`) admin gate-এর credential হিসেবে
গৃহীত — verification + replay-guard + expiry অপরিবর্তিত, ভুল কোড কিছুই দেয় না।
**সতর্কতা:** একই কোড দুবার পাঠালে `403 step_up_required` (replay guard) — প্রতি request-এ নতুন কোড।
`admin_step_up.ts`-এ logic extract করা হয়েছে (monolith না বাড়িয়ে)।

## ৭. আরও দুটি trap যেগুলো "অকেজো" নয় কিন্তু ধোঁকা দেয়

* **Deploy**: `supremeai-mcp-tower-live`-এ `autoDeploy: false` → commit push করলেই লাইভ হয় না;
  Render থেকে **Manual Deploy** চাপতে হবে, নাহলে পুরোনো কোডই সার্ভ করবে।
* **`dist/`**: Render-এ `npm run build` চলে, কিন্তু লোকালি `node dist/index.js` চালালে
  `npx tsc` আগে দরকার — নাহলে পুরোনো build।
* **Cloudflare mirror** (`public-mirror/functions/api/mcp-tower/[[path]].ts`): শুধু
  `health|services|deployments|stream|release` public; `/mcp` ও `/auth` মিররে **নেই** —
  সেটাই ঠিক (auth surface edge-এ replicate করলে দুই জায়গায় দুই নিয়ম হতো)। base URL
  হিসেবে Render origin-ই ব্যবহার করুন।

## ৮. যা এখনো ইচ্ছাকৃতভাবে বন্ধ (by design, owner decision)

* `admin`/`supremeadmin` নাম দিয়ে কখনোই নয় — credential বা TOTP লাগবে (আপনি পরে admin-এর
  জন্য আলাদা database করবেন, তাই এখনই admin-by-name যোগ করা হয়নি)।
* অজানা নাম = `401`, কোনো guest fallback নেই।
* nama-only auth ডিফল্টে **ON**; বন্ধ করতে `MCP_SIMPLE_AUTH=false`।

---

## আপনার ৩টি ধাপ (এখনই)

1. **Render → `supremeai-mcp-tower-live` → Environment**: `MCP_CLIENT_REGISTRY_BACKEND=supabase`
   আছে কিনা দেখুন (blueprint-এ যোগ করা হয়েছে; পুরোনো সার্ভিসে একবার হাতে সেট করতে হতে পারে)।
2. **Manual Deploy** চাপুন (`autoDeploy: false`)। বুট লগে দেখুন:
   `[simple-auth] registry source = supabase:mcp_clients (clients=N)` — **N ≥ 1**, এবং কোনো
   `⚠️` লাইন নেই।
3. **Supabase → SQL Editor**: `core/database/supabase/mcp_clients_add_name.sql`-এর
   `INSERT`-এ শুধু নাম আর role বদলে চালান। তারপর:
   `https://supremeai-mcp-tower-live.onrender.com/mcp?client=<নাম>` — টোকেন ছাড়াই চলবে।
   (`GET /auth?format=json` সবসময় বলবে কোন কোন নাম এখন কাজ করছে।)

## যাচাই-এর রেকর্ড (এই branch-এ)

* `npm run test:ci` — **EXIT 0**, 104টি suite।
* `test_simple_name_auth.ts` — 13 checks; `test_client_registry_supabase_store.ts` — 30/30;
  `test_slot_verification.ts` — 26; `test_session_principal.ts` — 7 groups; `test_step_up*` — 20+28.
* `scripts/ci/new_code_budget_guard.py --check` — **PASS** (monolith shrink-only মানা হয়েছে;
  নতুন helper: `http/named_agent_path.ts`, `http/admin_step_up.ts`, `policy/client-scopes.ts`)।
* `scripts/ci/check_mcp_policy_parity.py` — **PASS** (151 combo + 63 tool map অভিন্ন)।
