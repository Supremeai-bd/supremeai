# SupremeAI Universal CI/CD, Lowest-Runtime & Production Deployment Architecture (Single Door SSOT)

Current release policy for this monorepo. PRs run on GitHub-hosted runners;
only trusted `main` verification may use the persistent personal runner.
Routine PRs may auto-land; protected changes and production releases keep
their existing approval gates.

---

> **⚠️ আপডেট (2026-12-16, #2336-এর ধারাবাহিকতা):** নিচের PR-landing বিবরণীর queue-লেন
> (`verify-pr` → `ai-evaluate-and-approve` → `owner-review-hold`/`rank-landing-gate` → `merge-verified-pr`,
> এবং main-push `auto-update-open-prs`/`queue-advance`) অবসর নিয়েছে। এখন PR-এর পুরো জীবনচক্র =
> `ci-pr.yml` (pull_request: checks → tests+codeql → native auto-merge, branch protection মেনে)।
> unified-pipeline.yml = কেবল trusted main: push → (PR-verified হলে gate-skip) deploy → mirror/ops sync।


## ১. মূল সাংবিধানিক উদ্দেশ্য (Prime Directive: Lowest Runtime & Zero Cloud Waste)

1. **দ্রুত যাচাই:** হোস্টেড PR-এ focused tests, আর পূর্ণ suite আলাদা schedule-এ। সব change-এ full Docker build নয়।
2. **স্বয়ংক্রিয় মার্জ:** সব আবশ্যিক ফল সফল এবং পরীক্ষিত merge SHA বর্তমান হলে routine PR squash-merge হয়। Protected path-এ owner approval অপরিবর্তিত।
3. **আলাদা deploy প্রমাণ:** কেবল বদলানো সার্ভিস deploy হয়। Runtime SHA এবং health আলাদাভাবে যাচাই হয়; অসুস্থ release নিজে থেকে rollback করে না।

---

## ১.১ অনুমোদিত ব্যাতিক্রমের রেজিস্ট্রি (Approved Exceptions Registry)

> **সাংবিধানিক বিধান:** কোনো নতুন নিয়ম বানিয়ে ব্যাতিক্রম চালানো যাবে না। শুধুমাত্র সুনির্দিষ্ট কারিগরি বা নিরাপত্তার কারণে যদি কোনো কাজের নিয়মে ব্যাতিক্রম ঘটে, তবে তা এই টেবিলে পূর্ব-নথিবদ্ধ থাকতে হবে:

| ব্যাতিক্রম (Exception) | প্রযোজ্য ক্ষেত্র | কেন এটি ব্যাতিক্রম? (Rationale) | বিকল্প সুরক্ষা মেকানিজম |
| :--- | :--- | :--- | :--- |
| **PR Cloud Sandbox** | সব পিআর, একই রিপোজিটরির PR-ও | ফর্ক পিআরে থার্ড-পার্টির অপিরীক্ষিত কোড থাকে, যা লোকাল মেশিনে চালালে লোকাল হোস্টের নিরাপত্তা ঝুঁকিতে পড়তে পারে। | লোকাল রানারের পরিবর্তে নিরাপদ ও আইসোলেটেড GitHub Cloud Runner (`ubuntu-24.04`)-এ চলবে। |
| **Short Preflight Gate (<30s)** | সিনট্যাক্স, লিন্ট ও রানার প্রাক-যাচাই | লোকাল রানার সচল আছে কি না তা আগে যাচাই করতে ১০-১৫ সেকেন্ডের একটি লাইটওয়েট ক্লাউড চেক প্রয়োজন। | ডিপেনডেন্সি বিল্ড সম্পূর্ণ বাদ দিয়ে শুধু রফ ও পাইথন রানার স্ক্রিপ্ট চালানো হয়। |

---

## ১.২ সার্বজনীন পাইপলাইন এক্সিকিউশন অর্ডার নীতি (Universal Job 1 Preflight Hierarchy Check Invariant)

> **🔒 Universal Job 1 Hierarchy Check Invariant (বর্তমান ও ভবিষ্যৎ সকল পাইপলাইনের জন্য):**  
> GitHub Actions-এ বর্তমানে বিদ্যমান এবং ভবিষ্যতে যত পাইপলাইন তৈরি করা হবে (PR CI/CD, Client Release, Ops Maintenance, Nightly Audit, Dependabot ইত্যাদি), সেগুলোতে এক্সিকিউশনের অর্ডার অপরিবর্তনীয়ভাবে নিচের ক্রম অনুসরণ করবে:
> 
> 1. **Job 1 (Stage 0): 4-Level Runner Hierarchy Preflight (`resolve_execution_tier.py`)**  
>    - প্রতিটি পাইপলাইনের **প্রথম কাজ (Job 1)** হিসেবে সর্বদা `<10` সেকেন্ডে রানার অগ্রাধিকার যাচাই সম্পন্ন হবে (Priority 1: `[self-hosted, local-pc]` -> Priority 2: Render CI Runner -> Priority 3: GitHub Ubuntu + Render Backend -> Priority 4: GitHub Emergency)।
> 2. **Job 2 (Stage 1): Tier 1 Fast Safety Gates (<30s)**  
>    - সিনট্যাক্স, লিন্ট, বাউন্ডারি গার্ড ও স্যানিটেশন চেক দ্রুত সম্পন্ন হবে (`fast-gate`, `runtime-readiness`)।
> 3. **Job 3 (Stage 2): Tier 2 Heavy Test Battery (কঠোর ক্রমানুসারে Tier 1-এর পরে)**  
>    - হেভি টেস্ট ব্যাটারি বা বিল্ড কাজসমূহ **কঠোরভাবে Tier 1 Fast Safety Gate এবং Runtime Readiness ১০০% সবুজ হওয়ার পরে** শুরু হবে এবং Job 1 দ্বারা নির্ধারিত রানার টায়ারে এক্সিকিউট হবে।
>    - **P5 (মাপা critical path):** GitHub Ubuntu fallback-এ Heavy দুই shard-এ সমান্তরাল — `battery` (pytest + coverage gate + MCP attestation) ও `guards` (Phase 0 ratchet/fuzz + similarity + advisory preflight)। check নাম `Tier 2: Heavy Test Battery (GitHub Ubuntu - Priority 3) (battery|guards)`; যেকোনো shard লাল = job লাল (required check নয়; recovery-র substring map অক্ষত)।
>    - **P5 (wait কমানো):** PR-এর নতুন push পুরনো run বাতিল করে (`cancel-in-progress`, আগে শুধু draft) — বাসি run শেষের জন্য ৫৬–২৬৩s অপেক্ষা আর নেই; merge `--match-head-commit`-এ বাঁধা। superseded run-এ Summarize চলে না। main push-এ live Rank-1-এর `update-branch` এখন queue ops job-এর প্রথম কাজ (heal/recovery/label sync-এর আগে, ~২৫s আগে)।
> 4. **Job 4: যাচাইকৃত মার্জ সিদ্ধান্ত (`PR Landing Decision`)**
>    - যাচাইকৃত সাধারণ PR স্বয়ংক্রিয়ভাবে স্কোয়াশ মার্জ হবে। সুরক্ষিত পরিবর্তনে আগে অনুমোদিত owner-এর সম্মতি লাগবে।
>    - **Approve/Rank-1-এর পর full rerun নয় (২০২৬-১২-১০):** branch update না হলে (একই head, base বর্তমান) owner Approve বা `queue:rank-1` label শুধু `PR Landing Decision` job (+dependents) rerun করে — `queue_landing_hold.wake_landing`; hold-দেওয়া run তখনো চললে Approve সীমিত অপেক্ষা করে। পুরো run শুধু তখন, যখন head কেবল WAITING run পেয়েছিল বা base পুরোনো। base retarget-এ (অন্য branch → main) CI-হীন head পেলে controller PAT দিয়ে close→reopen করে আসল CI চালায় (#2053)।
>    - **Rank 1-এর আগে কোনো rerun নয়:** CI pass করা PR admin approval বা rank-এর অপেক্ষায় থাকলে কিছুই আবার চলে না। Approve নিজে rerun করে না, শুধু Rank-1 waker চালায়: PR আসল Rank-1 হলে landing (base বর্তমান) বা update-branch (base পুরোনো)। Rank-1 না হলে পরে `queue:rank-1` label পেলে শুধু landing চলে (approve-করা owner-held run-ও — `owner_released_landing`)। labeled wake শুধু লেজের job-এর (landing শেষ) জন্য সীমিত অপেক্ষা করে, আসল চলমান CI-র জন্য নয়।
> 5. **ডিপ্লয়মেন্ট স্বাধীনতা (Deployment Independence Invariant):**  
>    - প্রোডাকশন ডিপ্লয়মেন্ট (`deploy-render-services`, `deploy-cloudflare`, `deploy-vercel`) এই রানার হায়ারার্কি অনুসরণ করে না। ডিপ্লয়মেন্ট সবসময় সরাসরি ক্লাউড রানারে (`ubuntu-latest`) এপিআই কলের মাধ্যমে চলে।

---

## ২. এন্ড-টু-এন্ড ৪-স্তরের এক্সিকিউশন ও ডিপ্লয়মেন্ট ফ্লোচার্ট

```mermaid
flowchart TD
    PR["PR opened, updated or ready"] --> Hosted["GitHub-hosted syntax, safety and focused battery"]
    Hosted --> Check{"PR Verification passed?"}
    Check -- "No" --> Block["Blocked: no merge"]
    Check -- "Yes, ready same-repo PR" --> Policy["Trusted-base decision on tested merge SHA"]
    Policy -- "Protected paths" --> Owner["Owner approval"] --> Land["Recheck exact candidate and squash merge"]
    Policy -- "Routine" --> Land
    Policy -- "Stale / unknown" --> Block
    Land --> Plan["main: plan changed service targets"]
    Plan --> Deploy["Per-service deploy + SHA attestation + health canary"]
    Trusted["Trusted main schedule / verification dispatch"] --> Runner["Local if available; otherwise hosted. Render CI dormant."]
```


---

## ৩. বিস্তারিত স্তরভিত্তিক কার্যপ্রণালী (Tier Breakdown)

### স্তর ১: পিআর ট্রিগার ও প্রাক-যাচাই (GitHub Cloud: ১০–২০ সেকেন্ড)
- **উদ্দেশ্য:** দ্রুত পিআরের সিনট্যাক্স, বাউন্ডারি গার্ড ও রানার স্ট্যাটাস যাচাই করা।
- **জব:** `fast-gate` এবং `runtime-readiness`।
- **রানটাইম অপটিমাইজেশন:** কোনো ভারি ডিপেনডেন্সি ইনস্টল না করে সরাসরি পাইথন স্ক্রিপ্ট ও `ruff` চালাবে।
- **রানার স্ট্যাটাস কুয়েরি:** কেবল trusted-main verification-এ `local-pc` প্রোব হয়।

### স্তর ২: ভারী টেস্ট ব্যাটারি (কঠোর ক্রমানুসারে Tier 1-এর পরে)

> **🔒 Tier 2 Sequence Lock Invariant:** Tier 2 হেভি টেস্ট ব্যাটারি কখনোই Tier 1-এর সাথে প্যারালালে শুরু হতে পারবে না। এটি কঠোরভাবে নির্ধারিত: `Tier 1: Fast Safety Gate (<30s)` এবং `Tier 1: Runtime Readiness & Boundaries (<30s)` উভয়েই ১০০% সবুজ (PASS) হওয়ার পরেই কেবল Tier 2 রানার সক্রিয় হবে (`needs: [fast-gate, runtime-readiness]`)।

#### 🥇 অগ্রাধিকার ১ (Primary): লোকাল সেলফ-হোস্টেড রানার (`local-pc`)
- **টার্গেট লেবেল:** `[self-hosted, local-pc]` (আপনার উইন্ডোজ পিসি)।
- **রানটাইম ব্যাপ্তি:** সাধারণত ৩–৫ মিনিট (উইন্ডোজ ফাইল সিস্টেমে সম্পূর্ণ হেভি ব্যাটারি, সিনট্যাক্স, অ্যাটলাস ও ডুপ্লিকেশন স্ক্যান)।
- **কাজের পরিধি (৯০–৯৫% হেভি লোড):**
  - টার্গেটেড ইউনিট ও কম্পোনেন্ট গার্ড টেস্ট ব্যাটারি (`tests/unit/test_telemetry_event_bus_guard.py`)।
  - পাইথন ফুল কম্পাইল ও সিনট্যাক্স ভ্যালিডেশন চেক (`python -m compileall -q core/ scripts/`)।
  - ওয়্যারিং অ্যাটলাস ও আর্কিটেকচারাল ইন্টিগ্রিটি গার্ড (`scripts/ops/wiring_atlas.py --check`)।
  - রানটাইম বাউন্ডারি, সাইলেন্ট ফেইলিউর পলিসি ও লুপ প্যারিটি গার্ড ভেরিফিকেশন।
- **ক্লাউড খরচ:** **০ মিনিট (Zero Cloud Minutes)**।
- **অ্যাটেস্টেশন:** সফল হলে MCP Tower-এ রেজাল্ট প্রকাশ করে (`publish_ci_attestation.py`)।

#### অগ্রাধিকার ২ — Render CI (বর্তমানে নিষ্ক্রিয়)
Render থেকে নির্ভরযোগ্য build-quota তথ্য না পাওয়ায় resolver `known=False` ফেরত দেয়।
Quota অজানা হলে runner probe বা build নয়। Suspended runner বা metadata-only
ফলকে test evidence ধরা হয় না। Priority 4-ও কেবল নির্ভরযোগ্য quota সংকেত পেলে প্রযোজ্য।

#### অগ্রাধিকার ৩ — সক্রিয় GitHub-hosted fallback
PR (same-repository সহ) ব্যক্তিগত `local-pc`-তে চলে না; cloud fallback ব্যবহার করে।
Priority 1 শুধু বিশ্বস্ত `main`-এর scheduled/verification dispatch-এ প্রযোজ্য।
Unified-এর focused suite মার্জ যাচাই করে; আলাদা [Full Test Battery](../.github/workflows/unified-pipeline.yml) (absent — removed by #731)
প্রতিদিন এবং test workflow/runtime lock বদলালে `main`-এ স্বয়ংক্রিয়ভাবে Core, Gateway,
repo suite, Windows path contracts ও Tower যাচাই করে। ফল আলাদাভাবে প্রকাশিত হয়।

---

## ৪. স্তর ২খ: যাচাইকৃত PR-এর মার্জ সিদ্ধান্ত

`PR Verification` একই রান-এর syntax, readiness, safety, GoldenEval এবং hosted battery ফল পরীক্ষা করে। Skipped বা failed job গ্রহণযোগ্য নয়। লাইভ GoldenEval endpoint না থাকলে শুধু offline fixture check চলে। তারপর ready same-repo PR-এর `PR Landing Decision` base, head এবং পরীক্ষিত merge SHA আবার যাচাই করে।

Draft PR-এ CI checks চলবে, কিন্তু `PR Landing Decision` skip হবে।
`ready_for_review` ইভেন্টে নতুন run সেই সিদ্ধান্ত নেবে। Trusted guard তখনও
সর্বশেষ PR অবস্থায় draft বা বন্ধ PR-কে land করতে দেবে না।

| সিদ্ধান্ত | ফলাফল |
| --- | --- |
| `AUTO_MERGE` | যাচাই সফল, পরিবর্তন admin-critical নয় (§৫.২) — অথবা admin-critical কিন্তু org owner একই পরিবর্তন Approve করেছেন (`reason=owner_approved`)। |
| `BLOCKED` | আবশ্যিক CI অসম্পূর্ণ/ব্যর্থ, candidate বদলেছে, অথবা প্রমাণ বা verdict অজানা; কারণ লগে থাকে, অনুমোদন চাওয়া হয় না। |
| `OWNER_REVIEW` | যাচাই সফল, কিন্তু পরিবর্তন admin-critical (§৫.২)। PR `hold:owner-review` পেয়ে queue-এর বাইরে যায়; org owner-এর PR **Approve** লাগে। বাকি queue চলতে থাকে। |

**একটিই merge job।** এটি approval-এর পরেও বর্তমান PR head, `main` tip এবং CI-তে ব্যবহৃত merge revision মিলিয়ে দেখে। `gh pr merge --match-head-commit` মিউটেশনে head শর্তও প্রয়োগ করে। workflow আর CI-এর পর branch update করে না বা `--auto` দিয়ে পরের merge queue করে না। Candidate বদলালে নতুন PR event/run-এ যাচাই করুন; পুরনো run পুনরায় চালালে তার SHA বদলায় না। টার্মিনাল থেকে merge দিয়ে gate পাশ কাটানো নিষিদ্ধ।

**Trust ও rollout:** guard পরীক্ষাধীন PR থেকে নয়, তার base commit থেকে চলে। পুরোনো base-এর CLI নতুন SHA arguments না চিনলে workflow সেটি চালিয়ে approval চায় না: `BLOCKED` ও `legacy_trusted_base_guard` কারণটি দেখায়। অন্য CI checks স্বাভাবিকভাবেই চলে; এই notice কোনও check মওকুফ বা merge authorization নয়। প্রথম policy-change PR-টি বিদ্যমান owner review ও repository rules মেনে land করতে হবে। Repository branch rules অক্ষত রাখুন, এবং **required reviewers শুধু `production-approval` environment-এ** রাখুন — `production` environment-এ reviewer রাখলে GitHub প্রতি job-এ আলাদা "Review deployments" prompt দেয় (matrix deploy-এ প্রতি service leg-এ একটি), ফলে প্রতি PR-এ manual approval লাগে কিন্তু কোনও বাড়তি সুরক্ষা আসে না। বিস্তারিত নিয়ম: `.github/workflows/unified-pipeline.yml`-এর ENVIRONMENT RULE। `--match-head-commit` শুধু head atomically পিন করে; শেষ recheck-এর পর অন্য পথে `main` বদলানোর race বন্ধ রাখতে GitHub-এর up-to-date branch protection (merge identity-র জন্যও, bypass ছাড়া) প্রয়োজন।

---

## ৫. সুপ্রিমএআই এআই ভেরিফিকেশন গেট (AI Semantic Gate via SupremeAI Key Pool)

যখন পিআরে গুরুত্বপূর্ণ আর্কিটেকচারাল পরিবর্তন বা কোর সিকিউরিটি ফাইল পরিবর্তিত হয়, তখন সুপ্রিমএআই-এর নিজস্ব API Key Pool ব্যবহার করে এআই অডিট পরিচালিত হয়:

```
[PR Diff & Reflection] 
          ↓
[SupremeAI Key Pool Router] (rotates active keys from api_keys table)
          ↓
[LLM Semantic Audit] 
  ├── Security Boundaries (Secret leaks, permission bypass)
  ├── Anti-Bloat Invariant (Occam's razor, minimal patch verification)
  └── Zero-Recurrence Check (Regression test coverage)
          ↓
[CI verification result — not landing authorization]
```

**সিদ্ধান্ত-প্রোটোকল (calibration v2, `PROMPT_VERSION`):** আগে pool-এর প্রথম সাড়া-দেওয়া model-এর একক রায়ই চূড়ান্ত ছিল, তাই একই diff-এ কখনো পাস কখনো ফেল হতো (#1484-এ attempt 1 ফেল, rerun পাস)। এখন:

1. prompt-এ repo-র নিরাপত্তা-মডেল (trusted `ref: main` checkout + PAT বৈধ; PR-head কোড + secret অবৈধ), নির্দিষ্ট rubric ও few-shot উদাহরণ আছে; শুধু আকার/ফাইল-সংখ্যা bloat নয়।
2. প্রত্যাখ্যান (FAIL) হলে diff-এর কোনো পরিবর্তিত লাইন থেকে হুবহু `evidence` লাগবে — কোড দিয়ে যাচাই হয়; প্রমাণহীন FAIL ভোট নয়।
3. প্রথম বৈধ রায় অনুমোদন হলে পাস। প্রমাণসহ প্রত্যাখ্যান এলে ভিন্ন provider/model থেকে নিশ্চিতকরণ: ২টি একমত হলে সিদ্ধান্ত, দ্বিমত হলে তৃতীয় রায়ে সংখ্যাগরিষ্ঠ। আর কোনো বৈধ রায় না মিললে প্রত্যাখ্যান বহাল (fail-closed)। একই model-এর অন্য key দ্বিতীয় ভোট নয়।
4. দুর্বল model (`llama-3.1-8b-instant`) gate-এ ভোট দেয় না — `SEMANTIC_GATE_EXCLUDED_MODELS` দিয়ে বদলানো যায়।
5. প্রত্যাখ্যানের কারণ `rule at file:line` আকারে log ও `::error` annotation-এ দেখা যায় (কোড বা model-এর লেখা নয়)।

এই যাচাই landing সিদ্ধান্তের একটি ইনপুট। AI কোনও আবশ্যিক check মওকুফ করতে পারে না বা protected environment অনুমোদন করে না। PR-এর line count অথবা model confidence দিয়ে owner review চাওয়া হয় না।

---

## ৫.১ অনুমোদন বাজেট: কখন approve চাইতে হবে, আর কখন কখনও না

GitHub-এ **প্রতিটি job আলাদাভাবে** approval চায়, যদি সেই job-এ `environment:` থাকে আর সেই environment-এ required reviewer থাকে। আগে `unified-pipeline.yml`-এর **১০টি job**-এ `environment: production` ছিল — তাই একটি সাধারণ PR-ও ১০টি "Review deployments" prompt-এ আটকে থাকত, আর matrix deploy-এ প্রতি service leg-এ আরও একটি। এটা কোনও নিরাপত্তা দিত না, শুধু সময় নষ্ট করত।

এখন নিয়ম (workflow-এর উপরে **ENVIRONMENT RULE** কমেন্টে লেখা আছে, এবং `tests/ci/test_deploy_environment_split.py` + PR battery-তে pinned):

| job | environment | কেন |
| --- | --- | --- |
| `fast-gate`, `runtime-readiness`, `syntax-and-governance-gate`, `ai-evaluate-and-approve`, `render-heavy-gate-fallback`, `render-heavy-gate-emergency` | **নেই** | এদের environment-scoped credential দরকার নেই; approval নিলে শুধু প্রতি PR আটকাত |
| `owner-review-hold` | **নেই** | admin-critical PR-কে লেবেল দিয়ে queue-এর বাইরে রাখে ও bundle করে; কখনও থামে না, কখনও merge করে না |
| `deploy-and-verify`, `deploy-render-services`, `deploy-cloudflare`, `deploy-vercel` | `production` | প্রোডাকশন platform credential / `vars.RENDER_*_SERVICE_ID`; শুধু `main`-এ চলে, PR-এ কখনও নয়। `deploy-render-services` matrix, তাই প্রতি service leg-এ একটি approval |

**একবারের কাজ (manual, GitHub UI):** Settings → Environments → `production` → Required reviewers → মুছে Save করুন, যাতে deploy job-গুলো approve ছাড়া চলে। `production-approval` environment আর কোনও job ব্যবহার করে না (#1420) — admin approval এখন PR-এর Approve বাটন (§৫.২)।

**যদি LLM verdict ফিরিয়ে চান:** `GEMINI_API_KEY` / `GROQ_API_KEY` / `OPENAI_API_KEY` কেবল environment secret হলে `runtime-readiness`-এ সেগুলো খালি আসে এবং verifier deterministic boundary scan-এ নেমে আসে (warning দিয়ে পাশ করে)। চাইলে এই তিনটি **repository** secret হিসেবে যোগ করুন।

**নিয়ম ভাঙলে কেমন দেখায়:** PR check ঘণ্টার পর ঘণ্টা `waiting`-এ বসে থাকে, কোনও error নেই — কারণ GitHub অনুমোদনের অপেক্ষায়। নতুন `environment:` যোগ করার আগে এই টেবিল ও ENVIRONMENT RULE পড়ুন।

---

## ৫.২ কখন admin approval সত্যিই লাগে (#1420)

**নীতি:** অনুমোদন শুধু তখনই, যখন CI নিজে ঝুঁকিটা ধরতে পারে না — অর্থাৎ পরিবর্তনটা নিজেই নিয়ম/ক্ষমতা/প্রোডাকশন ডেটা বদলায়। "CI ফাইল ছুঁয়েছে" বা "অজানা folder" কারণ নয়। SSOT: `scripts/ci/tiny_brain_pr_guard.py` (`admin_reasons`)।

| শ্রেণি | কখন admin লাগে | উদাহরণ |
| --- | --- | --- |
| gate | landing/approval-এর কর্তৃপক্ষ বদলালে | `tiny_brain_pr_guard.py`, `merge_gate.py`, `security_gate.py`, `config/owner_approvers.json`, `owner-approval.yml` |
| gate (তালিকা) | `pr-battery.args` থেকে টেস্ট **মুছলে** (যোগ করা রুটিন) | `rules.yml` এখন `agent` শ্রেণিতে — যেকোনো পরিবর্তনে admin |
| secret | credential, auth, tenant isolation | `core/security/`, auth routes, `keygen.py`, Tower session auth, `.env*` (`.env.example` বাদে) |
| data | production schema migration | `core/alembic_migrations/`, `infrastructure/supabase/`, `migrations/` |
| deploy | production deploy/rollback/backup | `render.yaml`, render deploy scripts, unified-pipeline rollback lane (`rollback_service`), `db-backup.yml` |
| workflow (diff দেখে) | নতুন secret (ফাইলে আগে নেই), নতুন `write` permission, `pull_request_target`/`workflow_run`, নতুন `environment`, নতুন third-party action, landing/deploy job-এর ভেতরে পরিবর্তন | রুটিন step/script/timeout/version bump → **admin নয়** |
| **agent** (মালিকের নিয়ম, ২০২৬-১২-০৩ — সবসময়, diff দেখে নয়) | hack-এর কাজে লাগতে পারে এমন সব: agent-এর নিয়ম/নির্দেশনা (constitution `rules.yml`/`exceptions.yml`, generator ও প্রয়োগ-engine সহ); pre-commit/pre-push hook ও hook যা যা চালায় (প্রতিটি guard — trusted main-এর hook/roster থেকে পড়া তালিকা); Tower-এর tool/tool registry/tool access/action executor; agent-এর permission/tool allowlist/MCP server তালিকা | যেকোনো `AGENTS.md`/`CLAUDE.md`, `.agents/`, `.kilo/`, `mcp.json`, `.githooks/`, `scripts/git/`, `.pre-commit-config.yaml`, `.gitleaks.toml`, `scripts/ci/run_all_guards.py` ও তার সব guard, `mcp-control-plane/src/tools/`, `capability.registry.ts`, `dynamic/tool.registry.ts`, `actions/executor.ts`, `session_admission.ts`, `core/agent_tool_policy.py`, `core/mcp_allowlist.py`, `headless_agent_registry.py`, `rbac.py` |
| bridge | যাচাইহীন bridge submitter | `bridge/*` ব্রাঞ্চ, `bridge:verified-submitter` নেই |
| **code_budget** (#2034, P4) | নতুন ফাইল/ফাংশন শ্রেণির সীমা ছাড়ালে, বা ≥500L ফাইলের net growth আনুপাতিক allowance (`clamp(ceil(আগের আকার × pct%), floor, cap)`) ছাড়ালে — SSOT `rules.yml → code_budget_policy` (source/test/ci/exempt) | PR **লাল নয়**: fatal-gate শুধু warning দেয় (`--hold-on-overage`); trusted landing (`code_budget_landing.py`, API প্রমাণ) একই নীতিতে মেপে `OWNER_REVIEW` → CI + AI review-এর পরে `hold:owner-review`; admin AI review পড়ে **Approve = override**। প্রমাণ পড়া না গেলে hold (নীরব পাস নয়)। পুনঃমাপ: `calibrate_code_budgets.py` (ইতিহাসে hold rate: source 8.7%, ci 12.5%, test 2.8%) |

বাকি সব — docs, tests, `scripts/ci`-এর সাধারণ স্ক্রিপ্ট, provider core, mcp-control-plane — **সব required CI সবুজ হলেই auto-merge**। শেষ ১০০ merged PR-এ পুরনো নিয়মে ৯৬টি owner-এ যেত; এই নিয়মে ~২২টি।

**প্রবাহ:**
1. **PR আসামাত্র** `resolve-execution-tier`-এর `owner_approval.py precheck` একই SSOT (`admin_reasons`) দিয়ে API-diff যাচাই করে (PR code চলে না) — কিন্তু **শুরুতে hold নয়** (মালিকের নিয়ম ২০২৬-১২-০৭): admin PR-ও queue-তে থেকে full CI পায়, তারপর CI-র ফলসহ 🤖 AI PR Review (CI ফেল হলে fix না close-এর পরামর্শ, পাস হলে approve-পরামর্শ), তারপর landing-এর guard `OWNER_REVIEW` → `owner-review-hold` (`hold:owner-review`, rank সরে, queue থামে না; মন্তব্যে head SHA লেখা থাকে)। একই head আগেই hold-এ থাকলে precheck hold রাখে (rerun-লুপ নয়); নতুন commit এলে পুরনো hold সরে, CI + review আবার চলে।
2. একাধিক এমন PR থাকলে সবচেয়ে পুরনোটায় বাকিগুলো fold হয় (`owner_approval.py bundle` — main-push `auto-update-open-prs` ও landing hold থেকে) → **একটিই PR, একবার Approve**। conflict হলে সেটি আলাদা থাকে।
3. org owner (`config/owner_approvers.json`: itnjel, njelmedia, paykaribazaronline, SaifulHaqueNiloy, supremeaibd, ziaulhaquezia01) PR-এর **Approve** চাপেন। একমাত্র নিয়ম: যে account PR খুলেছে (PR author), তার নিজের Approve কখনও গণ্য নয়।
4. `owner-approval.yml` লেবেল সরায় ও landing আবার চালায় (main সরে গেলে নিজে update নয় — Rank-1 waker; PR তখন Rank-1 হলে তবেই update)। trusted-base guard approval যাচাই করে: review-এর commit = বর্তমান head, অথবা PR-এর নিজস্ব +/- পরিবর্তন হুবহু এক (main merge approval নষ্ট করে না; নতুন কোড করে)।
   - generated ফাইল (`scripts/ops/_INDEX.md`, `docs/generated/*`) এই ছাপে গোনা হয় না → index regen-এ আবার Approve লাগে না।
   - push-এ GitHub নিজে approval dismiss করলেও (stale-review dismissal) ছাপ হুবহু মিললে approval বহাল; মানুষের dismissal কখনো নয়।
   - **auto-sync PR (`sync/patch-*`):** public-এ allowlisted non-author owner যে patch Approve করে merge করেছেন, private PR-এর diff সেটার সাথে হুবহু এক ও patch sha256 মিললে আলাদা Approve লাগে না — মন্তব্য: "approved by X via supremeai-public#N"। কিছু না মিললে স্বাভাবিক hold।
5. PR স্বাভাবিক queue-তে ফেরে ও rank-1 হলে একবার full CI চলে, সবুজ হলে merge হয়।

## ৫.৩ Parallel CI, Rank-1-only merge (#2046)

- **#2046 থেকে:** Rank-1 নয় এমন **সুস্থ** PR-ও full CI পেতে পারে (queue-check exit 3 → `eligible=true`) — সমস্যা Rank 1-এর আগেই দেখা যায়। merge শুধু Rank 1-এ: সবুজ landing-এর পর concurrency-মুক্ত `Rank-1 Landing Gate` live rank দেখে; Rank 1 না হলে **লাল নয়** — `rank1=false`, `Merge Verified PR` skip (সবুজ hold)। Rank 1 হলে wake: BEHIND → update-branch (নতুন base-এ final CI → merge), নইলে শুধু gate job rerun (dependent merge-সহ, পুরো CI নয়)। অপেক্ষার বার্তা `::notice::`, `::error::` নয়। conflict/লাল/hold/draft PR আগের মতো হালকা WAITING। **runtime-saving default (বর্তমান):** non-rank-1 PR full CI পায় না; rank-1 হলে একবারই full CI। opt-in: repo variable `QUEUE_PARALLEL_CI=on` → Rank-2 pre-run full CI।
- **(kill switch / WAITING) শুধু আসল Rank-1** (প্রতি repo-তে queue-ক্রমে প্রথম open PR যা hold/conflict/লাল-CI-মুক্ত — `effective_head`) full CI পায়।
- বাকি PR-এর run হালকা (<৩০ সেকেন্ড, PR code চলে না): **conflict** থাকলে `queue:needs-fix`, **admin** লাগলে `hold:owner-review` (দুটোই queue-এর বাইরে), নইলে rank। লাল CI-র PR-ও স্বয়ংক্রিয় `queue:needs-fix`; fix push করলে ফেরে।
- **কেন:** main সরলেই landing guard (`pr_base_changed`) পুরনো base-এর CI বাতিল করে — আগের disjoint-parallel lane-এ এক দিনে ১০০ PR run-এর ৪৮টাই ছিল এমন পুনরাবৃত্তি। merge এমনিতেও এক-এক করে হয়, তাই গতি কমে না।
- **জাগানো (wake):** Rank-1 merge হলে main-push `auto-update-open-prs` পরের Rank-1-কে update করে (full CI)। Rank-1 merge না করে থামলে (লাল/conflict/admin) একই run-এর `queue-advance` job পরের Rank-1-কে জাগায় (BEHIND → update-branch, নইলে অপেক্ষা-run rerun)। Approve-এর পর `owner-approval.yml` একই কাজ করে। nightly sync শেষ fallback।
- **শুধু Rank-1-এর branch update হয়** (মালিকের নিয়ম): consolidation-এর পুরনো "stale-red refresh", nightly follower drain-এর BEHIND update ও Approve-এর পরের সরাসরি update-branch — তিনটিই বন্ধ; বাকি PR নিজের পালায় update হয়। ব্যতিক্রম শুধু consolidation fold (base-এ follower merge-এর আগে main merge)।

---

## ৬. হারনেস সিডি ও প্রোডাকশন ডিপ্লয়মেন্ট (Cloud-Native Direct API Deployment)

> **🚀 Deployment Independence Invariant:** প্রোডাকশন ডিপ্লয়মেন্ট (`Deploy changed Render services`, `Deploy Cloudflare Edge Mesh`, `Deploy Vercel Frontend Hook`) এই ৩-টায়ার/৪-টায়ার রানার হায়ারার্কি **অনুসরণ করে না**।
> - **কেন?** ডিপ্লয়মেন্ট হলো ক্লাউড API (Render, Cloudflare, Vercel) অর্কেস্ট্রেশন। এটি লোকাল পিসিতে চালানো বা লোকাল পিসির জন্য অপেক্ষা করানো সম্পূর্ণ নিষিদ্ধ (অন্যথায় ডেভেলপার ল্যাপটপ বন্ধ করলে প্রোডাকশন ডিপ্লয় আটকে যাবে)।
> - **কোথায় চলে?** ডিপ্লয় জবসমূহ সবসময় সরাসরি ক্লাউড রানারে (`ubuntu-latest`) চলে এবং ক্লাউড এপিআই-তে অনুমোদিত টোকেনসহ ডিপ্লয় ট্রিগার ও লাইভ হেলথ ভেরিফিকেশন পরিচালনা করে।

**Render release evidence:** forward deploy and rollback resolve the target and
credential name from [the service registry](../config/service_registry.yaml).
Each matrix job gets only its assigned deploy credential. CI never copies Vault,
provider, database or GitHub credentials to a service. For MCP the canonical
`RENDER_MCP_SERVICE_ID` selects the replacement Paykari service; CI resolves its
HTTPS host from the Render response for that ID. The old service/key is not tried.

The trigger requests the exact SHA, then the attestor matches the triggered
`deploy_id`, its `live` commit and the runtime `/release` SHA. Every runtime matrix
job also checks health if it could resolve its bound URL, even when another deploy
fails. The summary separates deploy, attestation and health: a healthy older
revision does not verify a failed release. Rollback stays explicitly approved
and exact-SHA; automatic schema or production rollback is not claimed.

See [automated verification and one-time owner setup](operations/manual-rollout-checklist.md).

---

## ৭. ইভেন্ট-ড্রিভেন ২৪ ঘণ্টার নাইটলি অডিট (Local-Wake Opportunistic Sweep)

- **ফিক্সড মিডনাইট ক্রন নিষিদ্ধ:** মধ্যরাতে আপনার পিসি বন্ধ থাকলে ক্লাউড মিনিট নষ্ট করার কোনো প্রয়োজন নেই।
- **পিসি অন হওয়া মাত্র ট্রিগার:** আপনার লোকাল পিসি চালু হওয়া মাত্রই যদি দেখা যায় সর্বশেষ অডিটের পর ২৪ ঘণ্টা বা তার বেশি সময় পার হয়েছে, তবে লোকাল রানার স্বয়ংক্রিয়ভাবে ব্যাকগ্রাউন্ডে সিকিউরিটি সুইপ ও ডিপ টেস্ট সম্পন্ন করবে।
- **ক্লাউড কোটা সাশ্রয়:** মাসে প্রায় ১,২০০+ ক্লাউড মিনিট সম্পূর্ণ সাশ্রয় হয়।

---

## ৮. সমস্যা ও সমাধান নির্দেশিকা (Troubleshooting & Invariants)

| সমস্যা | কারণ | স্বয়ংক্রিয় প্রতিকার |
| :--- | :--- | :--- |
| `MCP_TOWER_ATTESTATION_URL not configured` | রিপো ভ্যারিয়েবল অনুপস্থিত ছিল | Tower publication ঐচ্ছিক; সেট করা থাকলে বর্তমান backend URL ব্যবহার করতে হবে। |
| PR-এ `Checks 0` দেখানো (যেমন PR #543) | `pull_request.paths` ফিল্টারে `.github` অনুপস্থিত ছিল | `unified-pipeline.yml`-এ সব পিআরের জন্য চেক বাধ্যতামূলক করা হয়েছে, কোনো পিআর আনচেকড থাকবে না। |
| Render ডিপ্লয় এটেস্টেশনে `build_in_progress` ফেইলিওর (PR #542) | এটেস্টেশন স্ক্রিপ্টে পোলিং লুপ ছিল না | `render_trigger_deploy.py` exact deploy ID পোল করে; attestor provider/runtime SHA যাচাই করে। |
| লোকাল রানার অনলাইন থাকা সত্ত্বেও ফলব্যাকে যাওয়া | Actions API-তে `actions: read` পারমিশন ঘাটতি | `.github/workflows/unified-pipeline.yml`-এ পারমিশন নিশ্চিত করা হয়েছে। |
| ফর্ক পিআরে লোকাল রানার চলা | সিকিউরিটি থ্রেট | ফর্ক পিআর স্বয়ংক্রিয়ভাবে ক্লাউড ফলব্যাকে চলবে, লোকাল মেশিনে কখনো চলবে না (অনুমোদিত ব্যাতিক্রম)। |
| Render কোটা সংকট | অতিরিক্ত বিল্ড মিনিট খরচ | Quota অজানা হলে Priority 2 build চালানো হয় না। Priority 3 checkout/test Render quota ব্যবহার করে না। |
| টেস্ট ফেইল সত্ত্বেও মার্জের চেষ্টা | আনঅথরাইজড বাইপাস | ইনভেরিয়েন্ট #৪ ও #১২ অনুযায়ী মার্জ গেট ১০০% সবুজ টেস্ট ছাড়া মার্জ ব্লক রাখে। |
