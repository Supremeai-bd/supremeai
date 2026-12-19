# SupremeAI — সম্পূর্ণ Reality, Security ও Durability Audit

**তারিখ:** ২০২৬-১২-১৬ (UTC)<br>
**পরীক্ষিত private branch/SHA:** `arena/e2431e31-supremeai` · `19181252a4bde75cb111eb7f29b2194fa164c0e4`<br>
**Public Studio source:** `Supremeai-bd/supremeai-public` · `54cf3055507c12c8c2234d53d3a8641176be124f`<br>
**ধরন:** pinned-source audit, local checks ও read-only Supabase metadata; production data/payment/session mutation নয়<br>
**Citation convention:** private monorepo path-গুলো repository root থেকে; `Studio:<path>` হলো আলাদা Public Studio checkout-এর root-relative path, header-এ তার exact source SHA দেওয়া আছে (local reference checkout: `/tmp/supremeai-public-audit`).

> **রায়:** এই প্রমাণে **কোনো unconditional P0 নিশ্চিত হয়নি**। তবে API-key/BYOK flow ও top-up contract-এ source-confirmed গুরুতর ভাঙন আছে; Gateway session revocation ও persistence-এও বড় ঝুঁকি। কিছু Core cross-tenant প্রভাব এবং production durability এখনো deployment/runtime configuration-নির্ভর—তাই সেগুলোকে নিশ্চিত live exploit বলা হয়নি। **সমষ্টিগত স্বাস্থ্য-রেটিং: ৪.৪/১০**; API-key ও billing workflow ঠিক এবং production settings যাচাই না হওয়া পর্যন্ত customer-facing release-কে **BLOCK** ধরা উচিত।

## ১. প্রমাণের অর্থ ও সীমা

- **[SRC]** — নির্দিষ্ট SHA-তে route, handler, client বা deployment config পড়ে আচরণ নিশ্চিত; এই tag একাই deployed release-এর SHA প্রমাণ করে না।
- **[REPRO]** — isolated/mock environment-এ বাস্তব SDK/handler behavior চালিয়ে পুনরুৎপাদন।
- **[LIVE-META]** — Supabase/GitHub/deployment metadata read-only পরীক্ষা; user row বা secret value নয়।
- **[COND]** — প্রভাব runtime env, route selection, DB key role, concurrency বা persistent disk-এর ওপর নির্ভরশীল।
- **[UNVERIFIED]** — runtime evidence না থাকায় pass/fail কোনোটিই দাবি করা হয়নি।

**যা করা হয়নি:** production user row পড়া, login বা session তৈরি, API key/knowledge/preference write, payment/checkout বা webhook চালানো, credential ব্যবহার, বা production-এ mutation। Public Pages/Worker-এর live deployed SHA, Pages-এর effective env bindings, Render-এর runtime `SUPREMEAI_DB_PATH`/disk, runtime Supabase key role এবং বাস্তব payment settlement end-to-end যাচাই করা যায়নি।

## ২. Route reality: একই path মানেই একই backend নয়

রিপোর configuration-এ Studio API-র দুইটি পথ আছে:

1. `infrastructure/cloudflare-studio-proxy/wrangler.toml`-এ `EDGE_GATEWAY` service binding `supremeai-core-edge`-এ যায়; Worker-এর `/api/*` handler আগে ওই binding ব্যবহার করে (`infrastructure/cloudflare-studio-proxy/src/index.js:351-420`)। Edge worker-এর checked-in default `SUPREMEAI_BACKEND_URL` হলো Render Gateway (`infrastructure/edge-gateway/wrangler.toml:7-10`)।
2. সরাসরি Pages-origin বা embedded client-এর পথে `Studio:functions/api/[[path]].ts` কাজ করে। তার default backend-ও generated Studio contract-এর Render Gateway; `SUPREMEAI_EDGE_GATEWAY_URL` ও backend override ঐচ্ছিক (`Studio:functions/_lib/edge/http.ts:11-22`, `Studio:src/generated/studioContracts.ts:13-14`)। Dashboard/Pages runtime override প্রকাশ্যে যাচাই করা হয়নি।
3. Studio `apiClient` default Pages proxy থেকে challenge/502/503 পেলে Render backend-এ direct retry করতে পারে, কিন্তু `credentials: 'omit'` ব্যবহার করে (`Studio:src/services/apiClient.ts:330-500`)। Cookie-only login-এ fallback path-এ auth context তাই proxy path-সংলগ্ন নয়; runtime auth fallback পরীক্ষা করা হয়নি।
4. Render Blueprint-এর `supremeai-api` Docker service `gateway/Dockerfile` চালায় (`render.yaml:3-16`)। Gateway-এর `/api/user/knowledge` route verified identity `_require_uid` থেকে নেয় এবং per-user SQLite store filter করে (`gateway/service/compat/workspace.py:40-60`)।

**গুরুত্বপূর্ণ সীমা:** Core-এর `/api/user/knowledge` global list ও Core Hybrid RAG global retriever code-এ আছে, কিন্তু checked-in Studio defaults/Worker route অনুযায়ী স্বাভাবিক Studio request প্রথমে Gateway-তে যায়। তাই ঐ Core global-state defect-কে default public Studio-তে cross-user leak বলে গণ্য করা হয়নি। যদি production override/direct Core route ঐ path-এ পাঠায়, তখন ঝুঁকি কার্যকর হতে পারে—এ অংশ **[COND]**। `supremeai.live`-এর বর্তমান Worker SHA ও Pages binding না দেখা পর্যন্ত এই সীমা বজায় থাকবে।

## ৩. Category ratings

স্কোর ০–১০: ০ = ভাঙা/প্রমাণহীন, ৫ = মিশ্র বা বড় অজানা, ১০ = শক্ত ও runtime-এ যাচাইকৃত। এগুলো auditor-এর risk/quality rating, compliance certification নয়। সমষ্টি ১২টি category-র সমান-ওজন arithmetic mean।

| বিভাগ | রেটিং | কারণের সারাংশ |
|---|---:|---|
| Authentication ও session lifecycle | **3/10** | JWT validation শক্ত, কিন্তু Gateway bearer মেয়াদহীন; Core logout refresh-token revocation-এর মেয়াদ/Redis failure-এ দুর্বল। |
| Authorization ও tenant isolation | **4/10** | Gateway owner binding ভালো; Core preferences/knowledge/RAG-এ owner binding অসম্পূর্ণ, তবে default Studio path-এ প্রয়োগ conditional। |
| API key ও secret handling | **2/10** | UI/Gateway DTO mismatch, অকার্যকর generated key, plaintext JSON secret এবং Edge-এর false-success revoke/delete/probe। |
| Database/RLS ও data access | **6/10** | নির্বাচিত live table-এ RLS/owner policy আছে; key role, কয়েকটি policy/function/schema drift ও caller identity runtime-এ অজানা। |
| Billing ও entitlement integrity | **3/10** | Top-up client → Gateway → Core contract মেলে না; client local “paid” invoice/limit বাড়ায়। প্রকৃত payment bypass প্রমাণিত নয়। |
| Product/API contract truth | **4/10** | Knowledge UI/RAG path বিচ্ছিন্ন; কিছু route 501/404, আর key/billing response shape ভুল। |
| Persistence, backup ও recovery | **4/10** | Gateway default DB `/tmp`-এ; Render Blueprint-এ disk/path নেই। Backup/DR সফলতা ও runtime override অযাচাইকৃত। |
| AI/RAG safety ও cost control | **7/10** | Agent input/iteration caps, auth, trusted-MCP policy ও untrusted-web framing আছে; rate limiter isolate-local এবং Core RAG global। |
| Deployment/CI ও supply chain | **6/10** | Workflow/action pinning ও config validation ভালো; source-only PR security-scan coverage gap এবং deployed SHA attestation নেই। |
| Test/verification confidence | **5/10** | Edge suite সবুজ, কিন্তু browser failures আছে; Core/Gateway pytest dependency না থাকায় collection হয়নি। |
| Observability/operational truth | **4/10** | Admin health response-এ synthetic host metrics ও তিন probe থেকে বানানো `p95`; backup/DR runtime evidence সীমিত। |
| Architecture/maintainability | **5/10** | বড়, বহু-runtime monorepo; architecture map drift/unreachable modules আছে, যদিও broad syntax/CI checks চলে। |
| **সমষ্টি** | **৪.৪/১০** | সমান-ওজন গড়; “৪৪% secure” ধরনের পরিসংখ্যান নয়। |

## ৪. অগ্রাধিকারভিত্তিক findings

### P1-01 — API key/BYOK flow কার্যকর নয়; secret plaintext এবং revoke/delete সত্যতা নেই

**প্রভাব:** key তৈরি/দেখা/revoke-এ UI-র সাফল্য server authorization-এর সঙ্গে মেলে না; ব্যবহারকারী provider secret দিলে তা plaintext JSON-এ persist হয়। **[SRC]**; live deployed Worker SHA **[UNVERIFIED]**।

- Public `apiKeyService.createApiKey()` `/api/api-keys/create`-এ `secret: rawSecret` পাঠায় এবং response-এ `res.key`-কে string ধরে (`Studio:src/services/apiKeyService.ts:25-82`)। Gateway handler body persist করে `key: "sk-<uuid>"` তৈরি করে, তারপর `{key: rec}` ফেরায় (`gateway/service/compat/workspace.py:132-139`)। `res.key.slice(...)`-এ object পাওয়ায় client exception ছোড়ে—কিন্তু তার আগেই record save হয়েছে।
- Gateway `_verify_client_auth` signed `sk-supreme-*` বা configured env key যাচাই করে; `sk-<uuid>` তার accepted format নয় (`gateway/service/auth_verification.py:268-318`, `gateway/service/keygen.py:66-122`)। অর্থাৎ UI-তে তৈরি key-টি Gateway credential নয়।
- Gateway compat router-এ key list/create আছে, কিন্তু revoke/delete/update handler নেই। Edge utility upstream error-এ empty list বা success-shaped revoke/delete/PATCH দেয়; “probe” key পরীক্ষা না করে Gateway `/health` দেখে (`infrastructure/edge-gateway/src/routes/edgeUtilityRoutes.ts:123-218`)।
- User store JSON serialize করে record ফেরত দেয় (`gateway/service/storage.py:1040-1085`); এই path-এ envelope encryption/hash projection দেখা যায়নি। UI `secret` দিলে তা stored record-এ থাকে; **production record/secret পড়া হয়নি**।
- **সীমা:** Gateway identity resolver/store per-user scoped; এখানে cross-user database access নিশ্চিত হয়নি। সমস্যা হলো credential usefulness, secret-at-rest এবং truthful lifecycle।

**প্রস্তাবিত acceptance:** একটিমাত্র authoritative key issuer; raw secret কেবল create response-এ একবার, at-rest hash/encryption, list-এ masked DTO, server-side scopes/expiry/revoke; upstream failure-এ 502/503, মিথ্যা 200 নয়। Mounted-chain test: create → actual authenticated call → scope denial → revoke → 401।

### P1-02 — Top-up contract ভাঙা; client-side “paid” অবস্থা authoritative নয়

**প্রভাব:** default Studio top-up কার্যকর checkout/credit flow হিসেবে প্রমাণিত নয়; client যেকোনো non-throwing 2xx-এ local limit বাড়াতে পারে। **[SRC]**; real payment transaction চালানো হয়নি।

- Public client JSON body-তে `/api/billing/add-funds` কল করে (`Studio:src/services/billingService.ts:40-73`)। Gateway route user যাচাই করার পর স্পষ্ট 503 “Payment checkout is not configured” ফেরায় (`gateway/service/compat/workspace.py:174-184`)।
- Private Edge proxy 502/503/504-এ fallback origin-এ চেষ্টা করে (`infrastructure/edge-gateway/src/app.ts:170-204`)। Core `/add-funds` scalar `amount` query parameter চায়; একই JSON body-র contract নয় (`core/api/routes/billing_api.py:218-224`)। Core handler-এ তৈরি URL কেবল `status: pending` response—এই handler নিজে payment execute/settle করে না (`core/api/routes/billing_api.py:256-272`)।
- Public `billingService` `checkout_url` ব্যবহার করে না; response-এ invoice না থাকলে `status: 'paid'` fallback বানায় (`Studio:src/services/billingService.ts:40-72`)। `useCustomerStore.topUpTokens()` যেকোনো resolved response-এ local `monthlyTokensLimit` ও invoice বাড়ায় (`Studio:src/stores/useCustomerStore.ts:531-559`)।
- Core-এ পৃথক `/checkout` ও signed Stripe webhook code আছে; কিন্তু এই Studio top-up client সেটি ব্যবহার করে—এ প্রমাণ নেই।

**সৎ impact statement:** default source chain top-up-কে ব্যর্থ/অপ্রমাণিত করে; client-side entitlement display বিভ্রান্তিকর। এটি **server-side paid credit bypass বা বাস্তব টাকা হারানোর প্রমাণ নয়**। Credit শুধুমাত্র verified provider event/ledger থেকে authoritative হওয়া উচিত; local store entitlement নয়।

### P1-03 — Gateway account bearer token-এর মেয়াদ নেই; logout server-side revoke করে না

**প্রভাব:** চুরি/ফাঁস হওয়া Gateway user/admin bearer token স্বাভাবিক logout-এর পরও valid থাকতে পারে। **[SRC]**; কোনো token leak বা বাস্তব replay পরীক্ষা করা হয়নি।

- `studio_auth_login`, register ও admin login `_issue_signed_token()` ব্যবহার করে; এটি `generate_key()`-এ TTL দেয় না (`gateway/service/auth_routes.py:66-108, 173-206, 233-269`; `gateway/service/auth_verification.py:174-204`)।
- `verify_key()` expiry claim থাকলে যাচাই করে, কিন্তু legacy তিন-অংশের payload-এ expiry না থাকলে indefinite accept করে (`gateway/service/keygen.py:38-46, 79-121`)।
- Logout route bearer/session registry revoke করে না; trusted-browser cookie মুছে এবং client-কে bearer discard করতে বলে (`gateway/service/auth_routes.py:375-383`)।

**প্রস্তাবিত acceptance:** short-lived access token + refresh rotation, server-side session/JTI revoke, logout-all/devices flow, এবং token-family reuse detection; positive/negative tests-এ expiry, logout ও concurrent session revoke প্রমাণ।

### P1-04 — Core logout-এর refresh-token revocation ২৪ ঘণ্টায় শেষ হতে পারে

**প্রভাব:** Core refresh token ৭ দিন বৈধ, অথচ blacklist Redis TTL সর্বোচ্চ ২৪ ঘণ্টা; cookie-তে refresh token থাকা অবস্থায় logout হলেও token-এর revocation entry ২৪ ঘণ্টা পর মুছে যেতে পারে। তখন refresh route token-কে আর revoked না দেখে গ্রহণ করতে পারে, যদি tokenটি আগে single-use হিসেবে consume না হয়ে থাকে বা অন্য কোনো family/session revocation কার্যকর না থাকে। **[SRC]**; production Redis availability ও live replay পরীক্ষা করা হয়নি।

- `REFRESH_TOKEN_EXPIRE_DAYS = 7`, কিন্তু `BLACKLIST_TTL = 86400`; `revoke_token()` Redis entry-তে `min(ttl, BLACKLIST_TTL)` দেয় (`core/api/routes/auth.py:48-52`; `core/security/__init__.py:250-251, 300-327`)।
- Logout access token এবং refresh cookie-এর JTI revoke করতে চায় (`core/api/routes/auth.py:618-685`), কিন্তু স্বাভাবিক logout-এ refresh token-কে `refresh_used` single-use set-এ লেখা হয় না। Refresh route পরে `is_token_revoked()` ও `user_revoked` পরীক্ষা করে (`core/api/routes/auth.py:557-575`)।
- Redis manager অনুপস্থিত হলে `revoke_token()` কেবল process-local `_IN_MEMORY_BLACKLIST`-এ যোগ করে সফলতা ফেরায়; সাধারণ user revocation check Redis অনুপস্থিত/ব্যর্থ হলে fail-open (`core/security/__init__.py:300-327, 330-394`)। তাই বহু worker-এ logout-এর পর অন্য worker-এ token চলতে পারে।

**প্রস্তাবিত acceptance:** refresh-token blacklist TTL-কে token `exp` পর্যন্ত রাখুন বা persistent session family revoke করুন; logout-এ Redis unavailable হলে durable revoke ছাড়া success দেবেন না; outage ও ২৪ ঘণ্টা পার হওয়ার পর disposable test token দিয়ে replay-denial প্রমাণ করুন।

### P1-C01 — Supabase shared client-এর auth header user login-এ mutate হয়

**প্রভাব:** Core process-এর module-global Supabase client sign-in-এর পরে PostgREST requests-এ সর্বশেষ user token বহন করতে পারে। Concurrent request/owner-omitting query-তে RLS identity mismatch বা cross-user read/write সম্ভাবনা। **[REPRO][COND]**; production key role, exact deployed call topology ও exploitability যাচাই করা হয়নি।

- Core login সরাসরি shared `db.client.auth.sign_in_with_password` চালায় (`core/api/routes/auth.py:296-315`); Core DB layer একটি global `db.client` তৈরি করে, আর `service_client` আলাদা key থাকলে পৃথক—না থাকলে primary client-ই fallback (`core/database/supabase_client.py:48-100`)।
- Exact pinned `supabase==2.34.1` SDK source ও mock/no-network test-এ login-এর পর shared PostgREST `Authorization` user token-এ পাল্টেছে। Core-এ `db.client.table(...)`-এর ১২২টি non-test callsite পাওয়া গেছে; production `auth.sign_out` call পাওয়া যায়নি।
- **কেন conditional:** primary client-এর actual key role, production sign-in path, route mix ও concurrency effect অজানা। User rows বা real session দিয়ে পরীক্ষা করা হয়নি।

**প্রস্তাবিত acceptance:** per-request/per-user scoped PostgREST client; service-role client কখনো auth-user login/session state-এর সঙ্গে share নয়; caller `user_id` JWT `sub`-এর সঙ্গে bind; দুই user-এ concurrent login/query test, live data ছাড়া disposable DB-তে।

### P1-C02 — Gateway SQLite-র default path ephemeral; production durability অপ্রমাণিত

Gateway `SUPREMEAI_DATA_DIR` না পেলে `${tempfile.gettempdir()}/supremeai_data/gateway_state.db` ব্যবহার করে (`gateway/service/storage.py:36-43`)। Render Blueprint Gateway-কে free Docker service হিসেবে ঘোষণা করে, কিন্তু `SUPREMEAI_DATA_DIR`, `SUPREMEAI_DB_PATH` বা persistent disk দেখায় না (`render.yaml:3-16, 17-74`)। Runtime environment Infisical/dashboard থেকে override বা disk mount থাকতে পারে—তা **[UNVERIFIED]**; তাই data loss ঘটেছে বলে দাবি নয়।

**যদি** ephemeral default-টাই live-এ ব্যবহৃত হয়, restart/redeploy-এ Gateway users, webhooks, API-key records, knowledge metadata, preferences ও settings হারাতে পারে। Nightly workflow encrypted backup upload ও ৩০ দিনের retention ঘোষণা করে (`.github/workflows/db-backup.yml:61-69`), কিন্তু সফল production backup/restore প্রমাণ নেই। DR runbook-এর সর্বশেষ verification ২০২৬-১১-০৬; সেখানে RPO <২ মিনিট/RTO <১৫ মিনিট লক্ষ্য লেখা, তবে drill log ফাঁকা এবং rollback runbook-এ rehearsal নেই—লক্ষ্যগুলো runtime-এ মাপা হয়নি (`docs/DISASTER_RECOVERY_RUNBOOK.md:3, 10-15, 74-81`; `docs/runbooks/rollback.md:166-176`)। MCP Dockerfile-ও memory sidecar bake না করার কথা বলে; Render-এ sidecar availability অযাচাইকৃত (`infrastructure/mcp-control-plane/Dockerfile:92-96`)। Production path, mounted disk, backup/restore ও restart-after-write test দিয়ে durability প্রমাণ করুন।

### P2-C01 — Core-এর global knowledge/RAG ও user-supplied preference ID: direct-Core path হলে tenant boundary ঝুঁকি

- Core `/api/user/knowledge` handlers module-global `_USER_KNOWLEDGE_DOCS` পড়ে/লেখে; route-এ owner dependency/filter নেই (`core/api/routes/knowledge.py:428-483`)। Core Hybrid RAG-এ module-global `HybridRetriever`; `/index` ও `/hybrid-search` route নিজে auth dependency বা user scope দেয় না (`core/api/routes/hybrid_search.py:6-53`)। Core global middleware default-এ authentication চায়, তাই এটি unauthenticated exposure প্রমাণ নয়।
- Core preference GET/POST `user_id` query parameter সরাসরি DB filter/upsert-এ দেয়, অথচ JWT `sub`-এর সঙ্গে bind করে না (`core/api/routes/preferences.py:77-119, 122-124, 194-200`)। Live `user_preferences` RLS owner policy থাকলেও তা client JWT identity/key role-এর ওপর নির্ভরশীল।
- Default Studio route evidence Gateway-এর owner-scoped `/api/user/knowledge` ও `/api/v1/user/preferences` implementations-এ যায় (`gateway/service/compat/workspace.py:40-60`; `gateway/service/preference_routes.py:30-58`)। Core findings কার্যকর করতে Pages/Edge override/direct Core path লাগবে—**[COND]**; public UI-তে Core global data leak নিশ্চিত বলা হচ্ছে না।

### P2 — Knowledge “semantic RAG” UI/backend contract সম্পূর্ণ নয়

Public Studio-র `open_knowledge` action `ai-memory` tab খোলে (`Studio:src/components/app/executeAppDashboardAction.ts:111-116`); `FileProcessingPreviewModal`-এর কোনো importer নেই। Service-এ থাকা `search()`/`ask()`-এর consumer খুঁজে পাওয়া যায়নি (`Studio:src/services/knowledgeService.ts:66-93`)। Gateway `/api/v1/knowledge/ask-scribe` 501 দেয়; `/api/user/knowledge` কেবল metadata/preview record রাখে (`gateway/service/compat/workspace.py:40-82`)। ফলে UI code-এ “indexed/semantic grounding ready” বলা হলেও বাস্তব document ingestion/retrieval প্রমাণিত নয়।

### P2 — Admin health monitor-এ remote host metrics বানানো; `p95` sample নয়

Edge control-plane-এর `snapshot.host` CPU, RAM, RSS, uptime-সহ স্থির সংখ্যা ফেরায়, `hostHistory`-তেও একই সংখ্যা বসায় (`infrastructure/edge-gateway/src/routes/controlPlane.ts:99-127`)। তিনটি service-এর একবারের probe latency-এর সর্বোচ্চটিকে `p95LatencyMs` বলা হয়েছে (`infrastructure/edge-gateway/src/routes/controlPlane.ts:89-95, 142-151`); traffic/errors-ও zero literal (`infrastructure/edge-gateway/src/routes/controlPlane.ts:162-168`)। Remote host CPU/RAM Edge থেকে মাপা যাচ্ছে না বলে `null` দেখানো উচিত। এটি security breach নয়, কিন্তু incident response/ops সিদ্ধান্ত ভুল পথে নিতে পারে।

### P2 — Feature-flag-এর canonical store ও Gateway platform state আলাদা হতে পারে

Canonical flag-এর `core.feature_flag_service.set_flag()` DB persistence ব্যর্থ হলে exception তোলে (`core/feature_flag_service.py:45-66`), কিন্তু Gateway `studio_data.change_platform()` exception ধরে রেখে local `config['featureFlags']` বদলায় এবং `platform_settings`-এ সেটি save করে (`gateway/service/studio_data.py:197-234`)। এতে `feature_flags` SSOT ও Studio platform state আলাদা হতে পারে, অথচ request সফল দেখাতে পারে। কোন consumer কোন store পড়ে এবং production-এ divergence ঘটেছে কি না **[UNVERIFIED]**। SSOT write ব্যর্থ হলে fail/`persisted:false` দিন বা একটিমাত্র store থেকে সব consumer চালান।

### P2 — PR security-scan trigger ordinary source-only পরিবর্তন বাদ দিতে পারে

`.github/workflows/security-scan.yml:24-33`-এর PR path filter সাধারণ application source-only change cover করে না—আগের workflow validation-এ এটি পাওয়া গেছে। Workflow syntax validation pass করেছে, কিন্তু scanner-গুলো এই audit-এ চালানো হয়নি। Source-only PR-তে security scan gate না চলার বিষয়টি আলাদা CI test/guard দিয়ে নিশ্চিত ও সংশোধন করা উচিত।

## ৫. Database ও live metadata — যা বলা যায়/যায় না

**[LIVE-META]** Supabase project `xtvkltzmberxekoamala`-তে read-only catalog/RLS/auth/migration checks করা হয়েছে; production user row পড়া বা write নয়। পরীক্ষা করা `ai_memory`, `tenant_usage`, `graph_checkpoints`, `user_preferences`, `api_keys`, `task_history`, `conversation_context`-এ RLS enabled ছিল, কিন্তু `FORCE ROW LEVEL SECURITY` ছিল না। `ai_memory` ও `user_preferences`-এ owner policies দেখা গেছে; `graph_checkpoints`-এর policy পাওয়া যায়নি। Grant থাকা একা exposure প্রমাণ করে না; policy-less RLS table সাধারণত ওই role-এর জন্য deny করে।

Live `match_experiences` SECURITY INVOKER এবং explicit owner argument/predicate নেই; কিছু memory/learned-fact RPC-তেও nullable/missing owner argument পাওয়া গেছে। `ExperienceDatabase.find_similar()` PostgREST RPC-তে user ID পাঠায় না (`core/adaptive_engine/experience_db.py:520-558`; `core/adaptive_engine/supabase_vector_backend.py:121-138`); source `match_learned_facts` DDL-এও owner parameter নেই (`core/database/supabase_ddl_agents.py:90-115`)। Email optimal-hour ও Markdown semantic-search caller-ও owner scope ছাড়া shared semantic cache ব্যবহার করে (`core/services/email/email_service.py:212-222`; `core/api/routes/markdown.py:225-255`)—এগুলো **[COND]** isolation candidate, প্রমাণিত cross-user retrieval নয়। `match_experiences` return shape-এ `summary` থাকলেও backend caller `content` আশা করে। Source tenant-usage migration-এর caller-parameterized definer RPC live catalog-এ অনুপস্থিত ছিল; app callsite-ও পাওয়া যায়নি। Actual PostgREST primary key role, service-role usage path, grants/policies-এর পূর্ণ table-by-table authorization এবং business impact আলাদা disposable-user test ছাড়া নির্ধারণ করা যাবে না।

## ৬. নিরাপত্তার ইতিবাচক দিক

- Core JWT validation `exp`, `iss`, `aud`, `jti` চায়, refresh-as-access ঠেকায়; cookie mutation-এ double-submit CSRF আছে। Public path route-level security-কে bypass করে—এমন অনুমান করা হয়নি।
- Gateway private data identity `resolve_user_id`/`_require_uid` থেকে নেয়; body-র `user_id`-কে ownership authority ধরে না। User-store SQL query owner filter করে এবং user-store failure 503 দেয়, fake empty result নয়।
- Core API-key middleware authoritative store-এ প্রতি request check করে; revocation/cache fixes source/tests-এ আছে।
- Edge Agent route upstream-verified session ও guest denial করে; prompt 8,000 char, workspace 12 file, প্রতি file 6,000 char, recent turns 8, tool loop 5 iteration cap enforce করে। 10 executions/5 মিনিট limiter আছে, তবে isolate-local—একাধিক Worker isolate জুড়ে atomic নয়; Gemini key অনুপস্থিত হলে `fallback_chat` 200 limiter-এর আগেই ফেরে (`infrastructure/edge-gateway/src/routes/agentExecute.ts:256-369, 773`; `infrastructure/edge-gateway/src/lib/agentToolContracts.ts:15-35`; `infrastructure/edge-gateway/src/lib/agentRateLimit.ts:9-13`)। Trusted MCP host policy ও web-content untrusted framing আছে.
- Workflow review-এ 164 external action refs SHA-pinned, 103 local refs; 35 workflow files syntax/validity check pass করেছে।

## ৭. যাচাই/পরীক্ষার ফল

| পরীক্ষা | ফল | সীমা |
|---|---:|---|
| Tracked Python AST | 3,564 file-এ 0 AST syntax error | Runtime correctness নয় |
| JSON / JSONL / TOML / YAML / shell parsing | 171 / 2 / 13 / 90 / 28 parsed/checked | Config secrets/effective cloud env নয় |
| `make gates` | PASS; Ruff internally skipped | Ruff binary অনুপস্থিত ছিল |
| CI fatal-only Ruff subset | PASS | Full all-rules clean নয়; 1,193 diagnostics পাওয়া গেছে |
| Edge TypeScript + Vitest | 290/290 PASS | API-key utility fallback-এ dedicated Edge test পাওয়া যায়নি |
| Browser suite | 158 pass, 3 skip, 11 fail | Failures-এ profile/HITL issues, relay contract mismatch ও Chromium-dependent failures; full pass নয় |
| Core/Gateway targeted pytest | collection-এ পৌঁছায়নি | temporary venv-এ `pydantic_settings`/`fastapi`/`pydantic`/`sqlalchemy` dependencies অনুপস্থিত |
| Architecture scan | 2,080 module; 2,063 reachable; 17 unreachable | Checked-in map fresh scan-এর সঙ্গে drift করে |
| Supabase | metadata/catalog/RLS read-only | No user row, no production write, no key-role test |

Security scanner, production backup restore, rollback drill, payment provider flow বা exact live Pages→Worker→Edge release SHA এই continuation-এ চালানো হয়নি।

## ৮. অগ্রাধিকারভিত্তিক করণীয়

1. **P1-01:** API-key/BYOK endpoint-কে এক authoritative issuer/store-এ আনুন; `create → list → actual use → probe → revoke → delete` chain এবং failure status test করুন। Plaintext reusable secrets list/storage থেকে সরান।
2. **P1-02:** top-up client-কে provider checkout session-এ লাগান; signed/idempotent payment webhook ledger-এ settle না করা পর্যন্ত server credit দেবেন না। UI local `monthlyTokensLimit`-কে entitlement truth হিসেবে গণ্য করা বন্ধ করুন।
3. **P1-03:** Gateway user/admin bearer-এ bounded TTL ও server-side revoke/session registry যোগ করুন; logout, logout-all, device revoke এবং expired-token test দিন।
4. **P1-04:** Core blacklist TTL refresh JWT-এর `exp` পর্যন্ত রাখুন বা server-side session family revoke করুন; Redis outage ও ২৪ ঘণ্টা পর logout token replay-denial test দিন।
5. **P1-C01:** Core Supabase auth-state mutation/shared-client ব্যবহার সরিয়ে per-request user client ও service-only client আলাদা করুন; `user_id == JWT sub` enforce করে concurrency test করুন।
6. **P1-C02:** Render persistent disk অথবা managed durable store নির্দিষ্ট করে `SUPREMEAI_DATA_DIR`/`SUPREMEAI_DB_PATH` এবং backup/restore/redeploy test production evidence-এ যুক্ত করুন।
7. **P2-C01:** Core Knowledge/RAG/Preferences direct routes owner-scoped না হওয়া পর্যন্ত direct public use বন্ধ/deny করুন; feature-টি Gateway owner store-এ শুধু metadata নয়, durable content + retrieval সহ বাস্তবায়ন করুন।
8. **P2:** Health monitor-এ অমাপা resource metrics `null` দিন; actual sample count/history ছাড়া p95 label দেবেন না। Source-only PR-তে security scanners চালানোর CI guard যোগ করুন।
9. **Release gate:** production Pages env, `supremeai-studio` Worker release/`CF_COMMIT_SHA`, Edge release, Gateway runtime DB path/disk, Core primary DB key role এবং billing provider/webhook pairing-এর read-only evidence সংরক্ষণ করে এই conditional finding-গুলো পুনরায় rate করুন।

---

**চূড়ান্ত verdict:** **BLOCK (API keys ও top-up customer path)**; **P0 নিশ্চিত নয়**। Core refresh-token revoke TTL mismatch source-এ নিশ্চিত, কিন্তু live replay পরীক্ষা হয়নি; Core cross-tenant সম্ভাবনা, shared Supabase session context এবং Gateway persistence-এর production প্রভাব **শর্তসাপেক্ষ/অযাচাইকৃত**—এগুলোকে leak বা data loss ঘটেছে বলে রিপোর্ট করা হয়নি।
