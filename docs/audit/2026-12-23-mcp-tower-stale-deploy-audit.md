# MCP Tower বাসি বিল্ড অডিট — 2026-12-23

**অডিট রান:** FinalAuditMCPCheck (Job 582235) · **সংশ্লিষ্ট issue:** [#2694](https://github.com/Supremeai-bd/supremeai/issues/2694) · **গার্ড PR:** #2693 (২য় commit) · **তদন্তকারী:** ফাইনাল অডিটর এজেন্ট (MCP Tower + লাইভ প্রোব)

## এক লাইনে

লাইভ MCP Tower (`supremeai-mcp-tower-live.onrender.com`) এখনও **pre-reorg বিল্ড** চালাচ্ছে — মূল cause: Render সার্ভিসের `rootDir` পুরনো পাথ `infrastructure/mcp-control-plane`-এ আটকে; আসল পাথ এখন `infra/mcp-control-plane`, তাই প্রতিটি autoDeploy build ব্যর্থ হয় এবং পুরনো image-ই চলতে থাকে।

## প্রমাণ চেইন (সবই 2026-12-23 লাইভ প্রোব)

| # | প্রমাণ | উৎস | ফলাফল |
|---|---|---|---|
| ১ | লাইভ handshake | `/mcp` + `/mcp/zai-1` | `supremeai-control-tower v1.0.1`, protocol 2025-03-26/2025-06-18, **200 tools** |
| ২ | টুল-নাম যুগ | tools/list | সব GitHub টুল underscore নামে (`github_create_issue`, `github_list_prs`, `github_read_file`) — #2640 tombstones-এ 2026-10-29 থেকে retired |
| ৩ | write টুল অনুপস্থিত | tools/list | `github.push_file` / `github.create_branch` / `github.create_pr` কোনো নামেই নেই — অথচ সোর্সে আছে (`infra/mcp-control-plane/src/tools/integrations.tools.ts` L376-570+, টেস্টসহ: `test_push_file_hitl.ts`, `test_github_create_branch.ts`) |
| ৪ | Render config অমিল | Tower `render_list_services` (accountId=`render-mcp`) | service `supremeai-mcp-tower-live` (id `srv-dbv1u0ou01pc73cil0tg`) → **`rootDir: "infrastructure/mcp-control-plane"`**, autoDeploy=yes, branch main |
| ৫ | আসল পাথ | রিপো | `render.yaml` L103-107 সঠিকভাবে বলছে `rootDir: infra/mcp-control-plane`; রিপোতে `infrastructure/` ডিরেক্টরি নেই (reorg #2297-পরবর্তী) |
| ৬ | কাউন্টার-প্রমাণ | একই অ্যাকাউন্ট | `supremeai-primary-node`-এর autoDeploy="no" — সেটা stale নয়; tower-এর ক্ষেত্রে "autoDeploy yes + ভাঙা rootDir" = চিরস্থায়ী stale |
| ৭ | Tower write পাথ কাজ করে | Tower `github_create_issue` | issue **#2694** তৈরি সফল (zero-credential) — অর্থাৎ সমস্যা capability-র নয়, শুধু বাসি বিল্ড |

## কেন এত দিন ধরা পড়েনি

- CI টেস্টগুলো সোর্সের বিরুদ্ধে চলে — লাইভ ডিপ্লয়ের সাথে drift মেপে দেখে না।
- Deploy attestation বিল্ড-ব্যর্থতা দেখে না (Render ব্যর্থ build-এ পুরনো image চালিয়ে রাখে — health check পাস করে, তাই "healthy" দেখায়)।
- লাইভ নাম-drift (underscore vs dotted) আগের অডিটেও দেখা গিয়েছিল, কিন্তু "stale build" হিসেবে root-cause-এ ওঠেনি।

## Fix patch (ঠিক ধাপ)

1. **Render Dashboard** → `supremeai-mcp-tower-live` (`srv-dbv1u0ou01pc73cil0tg`) → Settings → **Root Directory**: `infrastructure/mcp-control-plane` → `infra/mcp-control-plane` → Save → **Manual Deploy → Deploy latest commit**।
   বিকল্প: Render API `PATCH /services/srv-dbv1u0ou01pc73cil0tg` দিয়ে rootDir আপডেট করে deploy trigger।
2. **In-repo fail-loud guard** (এই commit): `ops/ci/mcp_tower_live_conformance.py` — লাইভ tools/list-এ canonical write টুল (`github.push_file`, `github.create_branch`, `github.create_pr`) অনুপস্থিত হলে stale নির্ণয় + ঠিক ধাপ প্রিন্ট করে **exit 1**; ট্রান্সপোর্ট ব্যর্থ হলে exit 2; পার্স-ব্যর্থতায় কখনো সবুজ ভান নয়। মোড: লাইভ (default), `--fixture FILE` (offline), `--self-test` (অন্তর্নির্মিত ফিক্সচার)। ইউনিট টেস্ট: `tests/ci/test_mcp_tower_live_conformance.py` (**9/9 passed**, লাইভ নেটওয়ার্ক ছাড়া)।
3. **প্রতিরোধ (পরবর্তী ধাপ):** deploy attestation-এ "লাইভ টুল-কাউন্ট/নাম-সেট ≥ সোর্স-registered সেট" যোগ; Render blueprint (`render.yaml`) পরিবর্তন হলে live-config parity check চালু।

## সীমা ও সততা

- এই রানে আমরা Render সার্ভিস সেটিংস (rootDir) বদলাতে পারিনি — Tower-এর `render_manage` শুধু list/health/logs দেয়; rootDir বদল owner অ্যাকশন (ধাপ ১)।
- "Tower দিয়ে push" এই রানে সম্ভব হয়নি — কারণ বাসি বিল্ড; প্রমাণসহ নথিভুক্ত। Issue/PR/কমিট লেখার কাজ GitHub integration দিয়ে হয়েছে (commit `c331471`, PR #2693, issue #2694)।
- গার্ডটি লাইভ সার্ভারে কল করে, তাই এটা pytest সার্ভারে স্বয়ংক্রিয়ভাবে চলে না — শুধু pure লজিক টেস্ট হয়; লাইভ চেক ম্যানুয়াল/cron অপারেশন।
