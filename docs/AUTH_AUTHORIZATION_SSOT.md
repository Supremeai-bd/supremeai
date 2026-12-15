# SupremeAI Authentication & Authorization SSOT

> **Single Source of Truth — স্বীকৃতি ও কর্তৃত্বের একমাত্র নথি (owner directive 2026-12-15)**
>
> এই ডকুমেন্টই **নিয়মের SSOT**; ডাটাবেসই **ডেটার SSOT**; Admin Panel-ই **CRUD-এর একমাত্র পৃষ্ঠা**।
> কোড, এজেন্ট, workflow বা অন্য কোনো জায়গায় এই নিয়মের সাথে **overlap** থাকলে তার
> **১ম অগ্রাধিকার = hard cut** — কারণ লেখা (comment + `ssot_exceptions` এন্ট্রি) ছাড়া
> কোনো ব্যতিক্রম বৈধ নয়।

---

## ০. এক নজরে নিয়ম (Rule Summary)

| Role | Authentication (DB match) | Authority | 2nd Verification |
|---|---|---|---|
| **viewer** | `client name` মিললেই যথেষ্ত | role-এর allowed tools (read-only) | লাগে না |
| **agent** | `client name` মিললেই যথেষ্ত | role-এর allowed tools | লাগে না |
| **admin** | `client name` + `email` + `password` (**user-login-এর একই credential** — `POST /auth/login`) — সব DB-তে মিলতে হবে | role-এর allowed tools | viewer/agent-অনুমোদিত কাজে **লাগে না**; admin-tier কাজে **লাগে** (TOTP / WhatsApp / Telegram OTP) |
| **superadmin** | `client name` + `email` + `password` (**user-login-এর একই credential** — `POST /auth/login`) — সব DB-তে মিলতে হবে | role-এর allowed tools | উপরের মতোই |

সব ক্ষেত্রে সিদ্ধান্ত **ডাটাবেস থেকেই** আসে — কোডে কোনো হার্ডকোড কী/তালিকা/role-লুকআপ নেই।
যা মিলবে না বা DB-তে থাকবে না → **fail-closed** (৪০১/৪০৩; নীরব guest-fallback নেই)।

---

## ১. মূল নীতি (Core Principles)

1. **ডকুমেন্ট = নিয়মের SSOT।** Authentication/authorization-এর প্রতিটি নিয়ম এই ফাইলেই লেখা থাকবে; অন্য কোনো ডকুমেন্ট/কোড ভিন্ন কিছু বললে এটাই জয়ী।
2. **ডাটাবেস = ডেটার SSOT।** কোন client, কোন role, কোন tool-অনুমোদন, কোন ব্যতিক্রম — সব ডাটাবেসে থাকে; লাইভ সিদ্ধান্ত সবসময় DB পড়েই হয়।
3. **Admin Panel = একমাত্র CRUD পৃষ্ঠা।** add / update / edit / remove শুধু প্যানেল থেকে; সব পরিবর্তন audit-log-এ যায়।
4. **কর্তৃত্ব (authority) = role-এর allowed tools-এর উপর নির্ভরশীল।** Role-এর বাইরের কোনো ক্ষমতা কারো নেই।
5. **এজেন্ট/সিস্টেম = SSOT-অনুগত।** SSOT-এর সাথে overlap করা যেকোনো স্তর **hard cut** — শুধুমাত্র কারণ-সহ comment/exception থাকলে সেটা ব্যতিক্রম হিসেবে বৈধ (ধারা ৬)।

---

## ২. Authentication নিয়ম — কে কীভাবে authenticate হবে

### ২.১ admin ও superadmin — `client name` + `email` + `password`

> **প্রশ্নের উত্তর:** *"admin and superadmin authenticated হবে কীভাবে?"*
> → **ডাটাবেস থেকে — `client name` / (`email` + `password`) মিললে। এই `email`+`password`-ই
> হলো user login-এর credential (`POST /auth/login`) — login-এ যে যাচাই সাধারণ user নাকি
> admin তা ঠিক করে, সেই একই যাচাই-ই এখানে SSOT।**

- **বিদ্যমান login flow-ই যাচাইকারী** (`core/api/routes/auth.py` `login()`): `email` + `password` →
  Supabase `auth.sign_in_with_password` (একমাত্র credential store — `users`/`auth.users`) →
  **normal/admin সিদ্ধান্ত** আসে server-writable `app_metadata.role` অথবা `ADMIN_EMAILS`
  allowlist থেকে (user-writable metadata বাতিল — privilege-escalation বন্ধ)।
  আলাদা কোনো password store/যাচাই নেই।
- **DB match (সব মিলতে হবে):**
  1. `ssot_clients`-এ ওই `client name`-এর row থাকতে হবে, `status = active`, `role ∈ {admin, superadmin}`;
  2. ওই row-এর `email` পেশ করা email-এর সাথে মিলতে হবে;
  3. `password` যাচাই হয় **উপরের একই login-credential store**-এর সাথে — login-কালে
     যে যাচাইই normal/admin নির্ধারণ করে, সেটাই এখানেও কার্যকর।
- মিলে গেলে: **authenticated**, role = row-এর role। তারপর কর্তৃত্ব চলে role-এর allowed tools-এ (ধারা ৩)।
- যেকোনো অংশ না মিললে → ৪০১ (fail-closed; কোনো fallback role নেই)।
- **Task-wise ২য় যাচাই** (owner directive 2026-12-15): admin/superadmin-এর **admin-tier কাজে** (সেগুলো যেগুলো viewer/agent পারে না) ২য় verification লাগবে — **TOTP token**, অথবা **admin pre-set WhatsApp/Telegram OTP**। viewer/agent-অনুমোদিত কাজে এই ২য় যাচাই **লাগে না** (admin করলেও নয়)।

### ২.২ viewer ও agent — `client name` মিললেই যথেষ্ত

- কলার পেশ করে: `client name` (URL-এ `?client=<name>`, `/mcp/<name>`, `/agents/<name>/sse|mcp`)।
- **DB match:** `ssot_clients`-এ ওই `client name`-এর `active` row থাকলেই **authenticated** — অন্য কিছু (token, password, OTP) লাগে না।
- তারপর **authority নির্ভর করে role-এর allowed tool-এর উপর** — role-এর অনুমোদনের বাইরে কিছু করা যায় না।
- name না মিললে → ৪০১ (silent guest/anonymous fallback নেই); non-active row → deny।

### ২.৩ fail-closed নীতি

| পরিস্থিতি | ফল |
|---|---|
| DB-তে name নেই | ৪০১ — not-found |
| row আছে, `status ≠ active` | deny (pending / suspended / revoked / expired) |
| admin/superadmin-এ password/email mismatch | ৪০১ — credential mismatch |
| DB অপ্রাপ্ত / hydration ব্যর্থ | deny (fail-closed; নীরব অনুমোদন কখনো নয়) |
| একই name-এ একাধিক durable row | ৪০১ — ambiguous (অনুমান নয়) |

---

## ৩. Authorization — role-এর allowed tool-এর উপর নির্ভর

Authority-এর একমাত্র সূত্র: **`role_tool_grants`** (DB) — কোন role কোন tool চালাতে পারে।

| Role (rank) | সাধারণ পরিধি | উদাহরণ |
|---|---|---|
| `viewer` (0) | শুধু পড়া (read-only observability) | health/status/diagnostics পড়া |
| `agent` (1) | viewer + কাজের tool (autonomous work-order, bridge PR, tool-সম্পন্ন কাজ) | task claim, issue/PR কাজ, অনুমোদিত adapter tool |
| `admin` (2) | agent + infrastructure management, deployment, slot provisioning, registry CRUD | client/slot তৈরি-অনুমোদন, deploy/restart |
| `superadmin` (3) | admin + secret rotation, kill-switch, policy override | secret rotate, autonomy kill, policy change |

- **নিয়ম:** `tool` চালাতে হলে `role_tool_grants`-এ `(role, tool)`-এর `allow` এন্ট্রি থাকতে হবে (বা min-role threshold পূরণ হতে হবে)। DB-তে না থাকলে → deny (default-deny)।
- **Task-wise ২য় যাচাই-সূত্র:** `min_role > agent` অর্থাৎ কাজটি viewer/agent-এর জন্য বন্ধ → admin/superadmin সেটা করলে ২য় verification (২.১) ছাড়া অনুমোদন নেই। `min_role ≤ agent` হলে কোনো ২য় যাচাই নেই।

---

## ৪. ডাটাবেস কাঠামো — Admin Panel CRUD-যোগ্য (SSOT data)

সব টেবিল `public` schema-এ; panel-এর প্রতিটি add/update/edit/remove এই টেবিলে লেখে এবং `ssot_audit_log`-এ রেকর্ড করে।

```sql
-- ৪.১ clients: কে authenticate হবে এবং কোন role-এ
CREATE TABLE IF NOT EXISTS ssot_clients (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_name   VARCHAR(255) NOT NULL UNIQUE,   -- simple name (viewer/agent auth key)
    role          VARCHAR(50)  NOT NULL
                  CHECK (role IN ('viewer','agent','admin','superadmin')),
    status        VARCHAR(20)  NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','active','suspended','revoked','expired')),
    -- admin/superadmin: user-login credential-এর সাথে যুক্ত (আলাদা password store নয়;
    -- email+password যাচাই = POST /auth/login-এর একই Supabase auth store)
    user_id       UUID REFERENCES users(id) ON DELETE RESTRICT,   -- email -> users সারি
    email         VARCHAR(255),                   -- user login-এর email (admin/superadmin-এর জন্য NOT NULL)
    tenant_id     VARCHAR(64)  DEFAULT 'tenant_default',
    scopes        JSONB        DEFAULT '[]'::jsonb,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_by    VARCHAR(255)                     -- কে panel থেকে পরিবর্তন করেছে
);

-- ৪.২ roles: ভূমিকা ও র‍্যাঙ্ক (code-এর ROLE_RANK-এর সাথে মিলিয়ে রাখতে হবে)
CREATE TABLE IF NOT EXISTS ssot_roles (
    role          VARCHAR(50) PRIMARY KEY,
    rank          INT NOT NULL,                    -- 0 viewer, 1 agent, 2 admin, 3 superadmin
    description   TEXT
);

-- ৪.৩ allowed tools: কোন role কোন tool পাবে — authority-এর SSOT
CREATE TABLE IF NOT EXISTS role_tool_grants (
    id            BIGSERIAL PRIMARY KEY,
    role          VARCHAR(50) NOT NULL REFERENCES ssot_roles(role) ON DELETE CASCADE,
    tool_name     VARCHAR(255) NOT NULL,           -- exact tool id, অথবা 'prefix:*'
    effect        VARCHAR(10) NOT NULL DEFAULT 'allow' CHECK (effect IN ('allow','deny')),
    min_role      VARCHAR(50),                     -- threshold হিসেবে ব্যবহার করলে (task-wise step-up-এর ইনপুট)
    reason        TEXT,                            -- deny/বিশেষ ক্ষেত্রে কারণ (ঐচ্ছিক, তবে সুপারিশ)
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (role, tool_name)
);

-- ৪.৪ exceptions: SSOT-overlap-এর একমাত্র বৈধ পথ (কারণ বাধ্যতামূলক)
CREATE TABLE IF NOT EXISTS ssot_exceptions (
    id             BIGSERIAL PRIMARY KEY,
    area           VARCHAR(255) NOT NULL,          -- overlap কোথায় (module/path/tool)
    overlapped_rule VARCHAR(255) NOT NULL,         -- কোন নিয়ম overlap হচ্ছে
    reason         TEXT NOT NULL,                  -- ★ কারণ ছাড়া row বৈধ নয় (hard cut)
    approved_by    VARCHAR(255) NOT NULL,
    expires_at     TIMESTAMPTZ,                    -- মেয়াদ শেষ = ব্যতিক্রম বাতিল
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ৪.৫ audit: panel-এর প্রতিটি CRUD
CREATE TABLE IF NOT EXISTS ssot_audit_log (
    id            BIGSERIAL PRIMARY KEY,
    actor         VARCHAR(255) NOT NULL,
    action        VARCHAR(20)  NOT NULL CHECK (action IN ('add','update','edit','remove')),
    entity        VARCHAR(50)  NOT NULL,           -- ssot_clients / role_tool_grants / ...
    entity_id     VARCHAR(255) NOT NULL,
    before        JSONB, after JSONB,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

**সংক্ষেপে:** admin panel-এ "client add/update/remove", "role-টুল অনুমোদন edit", "exception add" — প্রতিটি বাটন শুধু এই টেবিলগুলোতে লেখে; authentication/authorization সিদ্ধান্ত প্রতিবার এখান থেকেই পড়ে।

---

## ৫. Admin Panel — CRUD চুক্তি

| কাজ | নিয়ম |
|---|---|
| **Add** | name unique; role ∈ `ssot_roles`; admin/superadmin হলে `email` + `user_id` (login-credential) বাধ্যতামূলক; নতুন row `status='pending'` — active করা আলাদা approval ধাপ। |
| **Update / Edit** | role বদলালে `role_tool_grants` অনুযায়ী ক্ষমতা সঙ্গে সঙ্গে বদলায়; `email`/`user_id` পরিবর্তনে re-verify; সব ক্ষেত্রে `updated_by` + audit row। |
| **Remove** | soft-remove (`status='revoked'`) স্বাভাবিক; hard-delete শুধু superadmin + audit-এ কারণ সহ। Password কখনো panel-এ store/echo হয় না (শুধু `users.password_hash`-এ, user-login-এর মতোই)। |
| **Effect** | পরিবর্তন live — পরবর্তী auth-সিদ্ধান্তেই কার্যকর (TTL-cache থাকলে সেটার ঊর্ধ্বসীমা ≤ ৬০ সেকেন্ড)। |

---

## ৬. Agent Conformance — SSOT-এর সাথে সামঞ্জস্য (hard-cut নিয়ম)

**নিয়ম:** সব এজেন্ট (AI agent, CI bot, workflow, library) কাজ করবে **SSOT-এর সত্যের সাথে মিলিয়ে**। যেকোনো স্তরে SSOT-এর সাথে **overlap / duplicate / contradict** করা কিছু পাওয়া গেলে:

1. **১ম অগ্রাধিকার = HARD CUT** — ওই overlap-টুকরো অবিলম্বে বাদ/বন্ধ (কোনো প্রশ্ন ছাড়াই)।
2. **একমাত্র ব্যতিক্রম:** overlap-টির পাশে **কারণ-সহ comment** থাকলে (code comment + `ssot_exceptions` row — "কেন এই exception তৈরি হয়েছে") — তখন সেটা বৈধ ব্যতিক্রম হিসেবে থাকতে পারে, মেয়াদ ও অনুমোদনকারী সহ।
3. **কারণ ছাড়া exception = অবৈধ** — audit-এ ধরা পড়লে সরাসরি hard cut-ই কার্যকর।

**Overlap-এর উদাহরণ (non-exhaustive):**

- কোডে হার্ডকোড role-তালিকা / আলাদা auth-পথ (duplicate authentication logic);
- DB-বহির্ভূত client registry (env-ভিত্তিক allowlist, local file registry — dev-ব্যতীত);
- SSOT-এর `role_tool_grants` ছাড়া টুল-অনুমোদনের দ্বিতীয় কোনো সূত্র;
- admin-কে name-মাত্র দিয়ে privileged কাজে দেওয়া (২.১-এর শর্ত ছাড়া);
- viewer/agent-কে token/OTP ছাড়া বাইরে কিছু দেওয়া, অথবা অনুমোদিত কাজে অপ্রয়োজনীয় বাধা দেওয়া।

---

## ৭. Enforcement Map (কোথায় বাস্তবায়িত)

| স্তর | মডিউল (MCP Tower) | দায়িত্ব |
|---|---|---|
| Name auth (viewer/agent) | `src/lib/simple_name_auth.ts` | DB row + name match → grant |
| Credential auth (admin/superadmin) | `src/policy/user_login_auth.ts` + `src/policy/slot-verification.ts` | name + **email + password** match — যাচাই `POST /auth/login`-এর একই Supabase auth store |
| Task-wise ২য় যাচাই | `src/policy/task_step_up.ts`, `src/policy/step_up.ts` | admin-tier কাজে TOTP/OTP grant gate |
| OTP চ্যানেল | `src/policy/otp_channels.ts` | WhatsApp / Telegram OTP (pre-set) |
| Registry (DB SSOT) | `src/policy/client-registry.store.ts` (`mcp_clients`/`ssot_clients`) | clients/roles/scopes hydration |
| Tool authority | `src/tools/*.tools.ts` gates, `src/adapters/supabase/security.ts` | `role_tool_grants` অনুযায়ী allow/deny + step-up |
| Admin panel | (Studio) — এই টেবিলগুলোর CRUD | add/update/edit/remove + audit |

---

## ৮. পরিবর্তন ব্যবস্থাপনা (Change Management)

1. নিয়ম বদলাতে হলে **আগে এই ডকুমেন্ট** (SSOT), তারপর DB/panel, তারপর কোড — এই ক্রমে।
2. কোনো PR-এ এই ডকুমেন্টের বাইরে auth/authority-পরিবর্তন = overlap → **hard cut** (ধারা ৬)।
3. `ssot_exceptions`-এর প্রতিটি row-এর মেয়াদ ও audit review হবে; expired exception = স্বয়ংক্রিয় বাতিল।

---

_Owner directive 2026-12-15 — authentication SSOT: database + simple client name; admin/superadmin = client name + email+password (the existing user-login credential — `POST /auth/login` decides normal/admin); viewer/agent = client name; authority = role-allowed tools; overlap = hard cut unless reasoned exception._
