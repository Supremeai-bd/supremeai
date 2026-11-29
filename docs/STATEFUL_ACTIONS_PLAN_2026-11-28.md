# Stateful Actions Plan — Tool-Calling, Disambiguation Gate & Universal Inbox (মাঠ-যাচাই, 2026-11-28)

> **উৎস:** Owner-এর আর্কিটেকচার প্ল্যান — `@Phone Make a call to mom` উদাহরণে ৪-ধাপ
> pipeline (mention routing → alias/contact search → deterministic disambiguation gate →
> stateful continuation), Universal Inbox মাল্টি-চ্যানেল রিপ্লাই, এবং Hybrid Web+APK bridge।
> **Method:** প্ল্যানে উল্লিখিত **প্রতিটি ফাইল/মডিউল** এই monorepo-তে grep/খুলে যাচাই করা হয়েছে —
> কিছু ধরে নেওয়া হয়নি। Branch `arena/a538bdfb-supremeai`, PR #972-তে ল্যান্ড করবে।

## ১. সত্য-মানচিত্র: প্ল্যানের ধাপ vs রিপোর বাস্তবতা

| প্ল্যানের ধাপ | আমাদের বাস্তব অ্যাসেট (প্রমাণ) | স্টেটাস |
|---|---|---|
| **১. `@Phone`/`@Mail` mention routing + structured intent** | `core/intent_router_v2.py` — LLM gatekeeper → কঠোর JSON `{action, confidence}` + regex fallback; voice চ্যানেল এই লুপেই যায়। কিন্তু `@`-mention prefix রাউটিং নেই | **PARTIAL** |
| **২. Relationship alias + `contacts.resolve`** | `core/services/user_memory_engine.py` (durable user memories — alias সংরক্ষণের জায়গা আছে); কিন্তু **contacts store / telephony domain = শূন্য** (repo-wide grep: 0 hit) | **PARTIAL** |
| **৩. Deterministic Disambiguation Gate** | `core/services/hitl/` — **আসল HITL engine আছে**: `suspend_for_approval`, CAS transition, `hitl_ledger.py`। শুধু "candidates>1 OR confidence=LOW → choices" gate function নেই | **PARTIAL** |
| **৪. Stateful turn continuation** | `core/services/hitl/resume_token.py` — HMAC one-time resume token, **মাল্টি-দরজা** ("one-bridge-many-doors": ড্যাশবোর্ড/টেলিগ্রাম/ইমেইল/মোবাইল সব দরজা খোলা) + conversation storage | **PARTIAL** |
| **৫. Universal Inbox** | `core/messaging/` — `MessagingProvider` protocol + Telegram/Email adapters + dispatcher + event bus; inbox aggregation endpoint নেই; **প্ল্যানের .tsx ফাইলগুলো (`UniversalInboxPanel`, `TaskApprovalCard`, `ChatInput` ইত্যাদি ১৩টি) এই monorepo-তে নেই** — retired studio-র জগৎ | **BACKEND-ONLY** |
| **৬. চ্যানেল send** | Email (`services/email/email_service.py`) + Telegram (`tools/social/telegram_bot.py`) send বাস্তব, adapter-wrapped; WhatsApp/Instagram/Messenger = নেই | **PARTIAL** |
| **৭. Phone call execution** | telephony/contacts কিছুই নেই; web deep-link (`tel:`, `wa.me`) contract করা যায় (zero-setup web bridge) | **MISSING** |
| **৮. Android APK bridge** | monorepo-র **বাইরের** প্রজেক্ট — owner সিদ্ধান্ত দরকার (OA-007) | **EXTERNAL** |

## ২. সবচেয়ে বড় আবিষ্কার — প্ল্যানের চেয়েও বেশি ফাউন্ডেশন আছে

`docs/CAPABILITY_REALITY_MATRIX.md` পর্যন্ত পুরনো ছিল (এই PR-এই সংশোধন): বাস্তবে **governed
ReAct tool-calling loop ইতিমধ্যে চলে** —

- `core/tool_loop.py` + `core/agent_tool_specs.py` (১০টি governed tool: `search_database`,
  `browser_open/inspect/screenshot/click/fill`, `execute_python_code` …) — তিন গেট
  (flag → registry → MCP policy); **R0 read সরাসরি, R2 state-change = মানব-অনুমোদন**
- `core/agent_chat_loop.AgentChatLoop` → `POST /api/agent/chat` (core) + gateway relay
  `/api/v1/agent/chat` (180s timeout, ReAct মাল্টি-স্টেপ)
- Voice socket `simulated: False` — একই governed লুপ (`tests/test_voice_intent_honesty.py` pin)
- Risk engine R0–R6: `core/mcp_policy.py` ↔ `infrastructure/mcp-control-plane/src/policy/risk.engine.ts` mirror

অর্থাৎ প্ল্যানের ধাপ ১+৩+৪-এর মেরুদণ্ড (intent → governed execution → HITL resume) **হাজির**;
দরকার শুধু contacts domain + deterministic gate + চ্যানেল-বিস্তার।

## ৩. ধাপে ধাপে কীভাবে (T0–T5)

| ধাপ | কাজ | কোথায় | প্রমাণ/গেট |
|---|---|---|---|
| **T0 (এই PR)** | মাঠ-যাচাই প্ল্যান + matrix সংশোধন | `docs/` | — |
| **T1 ✅ live** | Contacts foundation: `core/services/contacts/` (alias graph: mom ↔ আম্মু/মা/amu, resolver, **deterministic gate**, JSON store) + **`contacts_resolve` governed tool (R1, fleet-flag)** + `@Phone/@Mail/@Inbox` mention routing in `AgentChatLoop` (meta.surfaceHint + decider context) | `core/services/contacts/`, `core/tools/agent_tools.py`, `core/agent_tool_specs.py`, `core/agent_chat_loop.py` | `tests/test_contacts_t1.py` (30 tests); policy SSOT: schema → generator → দুই engine 114/114 runtime parity |
| **T2 ✅ live** | **HITL choice-card bridge**: `core/services/contacts/hitl_bridge.py` — ambiguous ফল → `suspend_for_approval` (fail-closed: কেবল ambiguous ঝুলে) + **মাল্টি-দরজা one-time resume token**; `submit_choice` = প্রার্থী-যাচাই (টোকেন নষ্টের আগে) → টোকেন-খরচ (replay-proof) → chosen-in-payload → `approve` (CAS, একবারই নির্বাহ); `contacts/` executor dispatch-table-এ (deterministic recording — কোনো বাহ্যিক পাঠানো নয়); ড্যাশবোর্ড দরজা থেকে chosen-ছাড়া approve = **fail-closed loud** | `core/services/contacts/hitl_bridge.py`, `core/services/hitl/dispatch.py` | `tests/test_contacts_hitl_t2.py` (11 tests) |
| **T3 ✅ live** | Send bridge: `core/services/contacts/send_bridge.py` — deterministic deep-link (`tel:+E164`, `wa.me?text=`, `mailto:`) নির্বাহ মাত্র R2 অনুমোদনের পরে; `contacts_send` governed tool (R2 = REQUIRE_APPROVAL): ambiguous → T2 choice-card, single HIGH → preview suspension; `contacts/send:` executor dispatch-table-এ; **ব্যাকএন্ড নিজে কখনো ডায়াল/পাঠায় না** — লিংক ডিভাইস খোলে (web zero-setup / APK native dialer) | `core/services/contacts/send_bridge.py`, `core/services/contacts/hitl_bridge.py`, `core/services/hitl/dispatch.py` | `tests/test_contacts_send_t3.py` (22 tests) | Send bridge: `MessagingProvider` দিয়ে preview→confirm→send (email/telegram live); **call = `tel:`/`wa.me` deep-link action payload** — web zero-setup; APK হলে native dialer | `core/messaging/` + contract | preview+confirm বাধ্যতামূলক R2 |
| **T4 ✅ live (backend)** | Universal Inbox backend: `core/services/inbox/registry.py` (সৎ চ্যানেল-registry: env-presence থেকে `live`/`not_configured`, personal channels সৎ `apk_bridge` = OA-007 দরজা) + `core/api/routes/inbox.py` (`GET /api/v1/inbox/channels`, `GET /api/v1/inbox/conversations` — /conversations/ store reuse, storage_coverage সৎ) + `api-schemas/inbox.schema.json` contract; adapter-side thread persistence = T4-পরবর্তী | `core/services/inbox/`, `core/api/routes/inbox.py` | `tests/test_inbox_t4.py` (10 tests) | Universal Inbox **backend**: channel-registry (Telegram/Email আগে) + aggregation endpoint (admin dashboard routes) + `api-schemas/` contract | `core/api/`, `api-schemas/` | UI = পৃথক সিদ্ধান্ত (studio retired) |
| **T5** | **মাঠ-যাচাই (2026-11-28):** `supremeai-public`-এ বিদ্যমান APK **নেই** — এটি Tauri v2 *desktop* app (`com.supremeai.desktop`, `src-tauri/`, `gen/android` অনুপস্থিত, কোনো gradle/APK artifact নেই)। সঠিক পথ: **Tauri v2 Android target** — `tauri android init` → `gen/android`-এ Kotlin shell; সেখানে `NotificationListenerService` + `RemoteInput` bridge + core-র সাথে sync socket। monorepo-তে device-session registry + sync API contract (T4-এর সাথে) | `supremeai-public` (Tauri v2) | **owner-সিদ্ধান্ত (2026-11-28, Rule 10 queue-reorder):** আলাদা রিপো নয় — `supremeai-public`-এর Tauri v2 থেকেই `tauri android init`; runbook: (১) `tauri android init` → `gen/android` commit, (২) Kotlin `NotificationListenerService`+`RemoteInput` bridge, (৩) sync socket → core inbox contract (T4), (৪) `tauri android build` CI + signing secrets। কাজ supremeai-public রিপোতে; **monorepo অর্ধেক ✅ live (T5a):** `core/services/devices/registry.py` (pending_pairing→user-confirm→active, sync ইভেন্ট-চ্যানেল একমাত্র উৎস inbox registry-র apk_bridge সেট, বাউন্ড 50/2000/200) + `core/api/routes/devices.py` (`/register`, `/{id}/confirm`, `/sync`, `GET /`, `GET /{id}/events` — fail-closed 503) + `api-schemas/devices.schema.json`; APK shell (T5b) = supremeai-public | `tests/test_devices_t5.py` (15 tests); **T5b ✅ delivered:** supremeai-public PR #211 merged (main `8efd460`) — committed `tauri android init` shell + Kotlin NotificationListenerService/RemoteInput bridge + T5a sync client (Living Protocol 10 patch lane, monorepo #978 → auto-PR); APK বিল্ড+সাইন public-র `build-android-tauri-apk` job-এ (owner dispatch/secrets); user-permission দরজা — unofficial API/scraping নয় |

## ৪. গভর্নেন্স ম্যাপিং (আপসহীন)

- **call / send = irreversible → R2** (preview + মানব-অনুমোদন বাধ্যতামূলক); **contacts.read = R1**
- প্রতিটি নতুন টুলের জন্য: `TOOL_SPECS` entry + `core/mcp_policy.TOOL_PROVIDER_ACTION` key +
  registry parity test — এই তিনটি না মিললে CI ফেল
- Personal channels (Messenger/IG/WhatsApp) = **শুধু APK দরজা** — কোনো unofficial scraping/API নয়
- Alias graph = deterministic data, LLM-এর হাতে নয়; LLM শুধু intent-এর structured params বের করে

## ৫. Honesty নোট

- Public chat relay (`/v1/chat/completions`) আজও tool-call করে না — stateful actions যাবে
  governed agent surface (`/api/agent/chat`, voice ws) দিয়ে; relay-তে গেলে web-grounding/
  URL-open-এর মতো deterministic pre-hook প্যাটার্ন লাগবে
- প্ল্যানের ১৩টি frontend ফাইল এই monorepo-তে নেই — UI কাজ এখানে ল্যান্ড করতে পারে না;
  contract-first (backend + api-schemas) এখনই ল্যান্ডযোগ্য, UI আলাদা সিদ্ধান্ত
- APK-র "০% ব্যান-রিস্ক" দাবি মোটামুটি সঠিক (official user-permission surfaces), তবে Play
  policy + স্পষ্ট user consent দরকার — সেটা APK প্রজেক্টের scope
