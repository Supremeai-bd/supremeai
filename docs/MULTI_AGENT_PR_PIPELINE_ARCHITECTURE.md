# মাল্টি-এজেন্ট অটোমেটেড PR পাইপলাইন আর্কিটেকচার ও অপারেশনাল গাইড (SupremeAI)

> **⚠️ ঐতিহাসিক নথি (2026-12-16, #2336-এর ধারাবাহিকতায় আপডেট):** PR কিউ CI সিরিয়ালাইজেশন লেন অবসর নিয়েছে —
> `pr-queue-events.yml` / `pr-queue-controller.yml` / `_ci-queue-ops.yml` মুছে গেছে এবং unified-pipeline এখন
> কেবল trusted main (push → PR-verified হলে সোজা deploy → sync) চালায়। প্রতিটি PR এখন **`ci-pr.yml`**-এ সরাসরি
> `pull_request` ট্রিগারে CI পায় (checks → tests+codeql → GitHub native auto-merge), আর
> `config/pr_pipeline_queue.yaml` কেবল এজেন্ট-MCP-প্রাধিকরণ (agent re-rank/reconcile) ও nightly
> `pr-queue-rank-sync`-এর SSOT। নিচের queue-advance/auto-update/landing-job-এর বর্ণনা তাই ইতিহাস —
> বর্তমান সরল প্রবাহের জন্য `docs/PR_TO_PRODUCTION_LIFECYCLE.md` দেখুন।

## ১. নির্বাহী সারসংক্ষেপ (Executive Summary)

যখন একাধিক AI এজেন্ট (`arena/*`, `agent/*`, `bridge/*`, `claude/*`) একই সময়ে `Supremeai-bd/supremeai` এবং `Supremeai-bd/supremeai-public` রিপোজিটরিতে সমান্তরালভাবে কাজ করে ও একাধিক PR ওপেন করে, তখন প্রথাগত ফিক্সড-র‍্যাঙ্ক CI পাইপলাইনে ৫টি বাস্তব (Real-Life) বটলনেক দেখা দেয়। এই ডকুমেন্টে আজকের লাইভ কোডবেস ও PR কিউ বিশ্লেষণ থেকে উদ্ঘাটিত প্রকৃত রুট-কজ এবং আমাদের ইমপ্লিমেন্ট করা স্বয়ংক্রিয় (Self-Healing, Non-Blocking, Flight-Deck Aware) সমাধানগুলোর পূর্ণাঙ্গ নকশা ও ব্যবহারবিধি লিপিবদ্ধ করা হয়েছে।

---

## ২. বাস্তব জীবনের মূল সমস্যাগুলো (Real-Life Root Causes Found in Production)

লাইভ কোডবেস (`main` @ `3058d2f`) এবং ওপেন PR-গুলো (`#1143..#1215`, `#1209`, `#1211`, `#1214`) অডিট করে নিচের ৬টি প্রকৃত সমস্যা শনাক্ত করা হয়েছে:

### সমস্যা ১: Head-of-Line (HoL) Queue Deadlock
- **কী ঘটছিল:** Rank-1 PR (যেমন `#1157` বা `#1209`) যদি কোনো Tier-1/Tier-2 চেক ফেইল করত, তবুও `scripts/ci/sync_pr_queue_labels.py` সেটিকে `status: open` হিসেবেই ধরে রাখত। ফলে তার পেছনে থাকা সম্পূর্ণ সুস্থ ও মার্জযোগ্য PR-গুলো (`eligible=false`) ঘণ্টার পর ঘণ্টা আটকে থাকত।
- **প্রমাণ:** `#1209` `AI Semantic PR Verification Gate`-এ ফেইল করার পরেও Rank-1 স্লট দখল করে `#1211` ও `#1214`-কে ব্লক করে রেখেছিল।

### সমস্যা ২: মাল্টি-ফাইল PR-এ `DIFF_CHAR_LIMIT = 100,000` ও টেস্ট-ফিক্সচার ফলস পজিটিভ
- **কী ঘটছিল:** `scripts/ci/ai_semantic_pr_verifier.py` কেবল ১-২টি `core/security/*` ফাইল স্পর্শ করলেও `--pr` মোডে পুরো `gh pr diff` (সব টেস্ট ও নন-রিস্ক ফাইলসহ) লোড করত। এছাড়া CRLF ফাইল ভুলবশত LF-এ রূপান্তরিত হলে পুরো ফাইল `+` ডিফ হিসেবে গণ্য হয়ে ডিফ `200,000+` ক্যারেক্টারে চলে যেত এবং পুরনো টেস্ট ফিক্সচার নতুন সিক্রেট হিসেবে রিজেক্ট হতো।
- **প্রমাণ:** `#1209` (`110,803` chars + `test_agents_unified.py` CRLF->LF ফলস হিট), `#1211` (`199,947` chars), `#1214` (`203,562` chars)।

### সমস্যা ৩: `main` পুশের পর `mergeStateStatus == BEHIND` রেস-কন্ডিশন ও ল্যাগ
- **কী ঘটছিল:** `main`-এ নতুন কমিট মার্জ হওয়ার পরপরই GitHub GraphQL API কয়েক সেকেন্ড পর্যন্ত `mergeStateStatus = "UNKNOWN"` অথবা ব্রাঞ্চ প্রোটেকশনের কারণে `"BLOCKED"` রিটার্ন করে। ফলে কেবল `mergeStateStatus == "BEHIND"` চেক করলে পিছিয়ে থাকা PR-গুলো (`#1211`, `#1214`) অটো-আপডেট থেকে বাদ পড়ে যেত।

### সমস্যা ৪: পূর্ববর্তী ইন-ফ্লাইট PR না দেখে কাজ করা (Cross-Agent Blindness & Stacked Worktree)
- **কী ঘটছিল:** একটি এজেন্ট কাজ শুরু করার সময় আগে থেকে খোলা PR-গুলোতে কোন ফাইল, কোন ক্লাস/ইনাম (`InputSanitizer`, `CheckResult`, `AnomalyDetector`) বা কোন ইস্যুতে কাজ চলছে তা না দেখেই একই ফাইলে বিপরীতমুখী পরিবর্তন করত অথবা আনমার্জড ব্রাঞ্চের ওপর স্ট্যাক করত। ফলে আগের PR মার্জ হওয়ার পর পরের PR রিরান হলেই `CONFLICTING` বা `ImportError` দেখা দিত।

### সমস্যা ৫: `config/pr_pipeline_queue.yaml` সরাসরি `main`-এ কমিট জনিত Livelock
- **কী ঘটছিল:** প্রতিবার নতুন PR খোলার সময় `main` ব্রাঞ্চে সরাসরি কিউ-ফাইল কমিট হলে চলমান Rank-1 PR মাঝপথে `BEHIND` হয়ে যেত এবং বারবার রিরান লুপে পড়ত।

### সমস্যা ৬: গভার্নেন্স ও প্রিফ্লাইট মেটাডেটা ঘাটতি
- **কী ঘটছিল:** MCP কন্ট্রোল প্লেনে নতুন `server.tool(...)` যোগ করার সময় বাধ্যতামূলক MCP `annotations` (`{ readOnlyHint, destructiveHint }`) বাদ পড়লে `test:annotations-floor` ফেইল করে (`#1198`/`#1211`), এবং PR বডিতে `## Reflection Evidence` (`why` + `alternatives_rejected`) না থাকলে `pr_preflight_guard.py` ফেইল করে।

---

## ৩. ইমপ্লিমেন্ট করা স্বয়ংক্রিয় সমাধান (Automated Solutions Implemented in PR #1216)

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                 SupremeAI Multi-Agent Self-Healing PR Pipeline               │
├──────────────────────────────────────────────────────────────────────────────┤
│  [Agent Pre-Work]                                                            │
│   └─► sync_pr_queue_labels.py --live-queue --flight-deck --files <paths>     │
│        ├─ লাইভ ওপেন PR র‍্যাঙ্ক, mergeable ও CI স্বাস্থ্য যাচাই              │
│        └─ ফাইল ওভারল্যাপ ধরা পড়লে আগেভাগেই বিকল্প/সমন্বিত ফিক্স              │
│                                                                              │
│  [Stage 0: resolve-execution-tier (<10s)]                                    │
│   └─► sync_pr_queue_labels.py --live-queue --check-pr <N>                    │
│        ├─ শুধু আসল Rank-1 (effective_head) -> eligible=true (full CI)        │
│        ├─ সুস্থ non-Rank-1 -> exit 3 parallel CI; merge শুধু Rank-1 gate-এ   │
│        ├─ বাকিরা হালকা WAITING: conflict/admin হলে queue-এর বাইরে, নইলে rank  │
│        └─ উচ্চ-র‍্যাঙ্কের PR CONFLICTING বা CI-FAILED হলে -> needs-fix;       │
│           পরের সুস্থ PR Rank-1 হয়ে queue-advance job-এ full CI-তে জাগে      │
│                                                                              │
│  [Tier 1: AI Semantic Verifier]                                              │
│   └─► ai_semantic_pr_verifier.py --pr <N>                                    │
│        └─ কেবল প্রকৃত HIGH_RISK ফাইলের ডিফ এক্সট্র্যাক্ট ও যাচাই              │
│                                                                              │
│  [Post-Merge on main: auto-update-open-prs]                                  │
│   └─► compare/{headRefOid}...main (ahead_by > 0) + ৩x Retry + Staggered      │
│        └─ UNKNOWN/BLOCKED ল্যাগেও নির্ভুলভাবে পিছিয়ে থাকা PR অটো-সিঙ্ক       │
└──────────────────────────────────────────────────────────────────────────────┘
```

### সমাধান ১: CI-Failure ও Conflict বাইপাসসহ নন-ব্লকিং কিউ (`scripts/ci/sync_pr_queue_labels.py`)
- `_pr_live_meta(repo, pr_num)` ফাংশনটি প্রতিটি খোলা PR-এর `files`, `mergeable`, এবং `statusCheckRollup` একসাথে পরিদর্শন করে।
- কোনো উচ্চ-র‍্যাঙ্কের PR যদি `CONFLICTING` হয় **অথবা** তার সর্বশেষ কমিটে কোনো সম্পন্ন চেক `FAILURE` / `TIMED_OUT` / `ACTION_REQUIRED` হয়:
  1. `effective_head()` (`--check-pr` ও `--next-pr` উভয়ের selector) ওই ভাঙা PR-কে স্কিপ করে ও `hold:needs-fix` দেয় (PR-টি ক্লোজ না করেই!)।
  2. পেছনের সুস্থ `MERGEABLE` PR Rank-1 হয়; `queue-advance` job তাকে full CI-তে জাগায়, সবুজ হলে অটো-মার্জ।
  3. ভাঙা PR-এ এজেন্ট নতুন ফিক্স কমিট পুশ করামাত্র (`headRefOid` বদলে গেলে) সেটি আবার স্বয়ংক্রিয়ভাবে সক্রিয় লেনে ফিরে আসে।

### সমাধান ২: এজেন্টদের প্রাক-কাজ রাডার — `--flight-deck` (`scripts/ci/sync_pr_queue_labels.py`)
যেকোনো এজেন্ট কোড পরিবর্তনের **আগেই** নিচের এক কমান্ডে চলমান সব PR ও নিজের টার্গেট ফাইলের ওভারল্যাপ দেখে নিতে পারবে:

```bash
python3 scripts/ci/sync_pr_queue_labels.py --live-queue --flight-deck \
  --files core/security/input_sanitizer.py infrastructure/mcp-control-plane/src/tools/integrations.tools.ts
```

আউটপুট JSON-এ প্রতিটি খোলা PR-এর `rank`, `mergeable`, `ci_failed`, `file_count`, এবং `overlapping_files` তাৎক্ষণিকভাবে পাওয়া যায় — ফলে এজেন্টরা:
1. একই ফাইলে কাজ চলা উচ্চ-র‍্যাঙ্কের সুস্থ PR থাকলে তার ডাটাস্ট্রাকচার/সিগনেচার দেখে সামঞ্জস্যপূর্ণ কোড লিখতে পারবে;
2. ডুপ্লিকেট ইস্যুতে পুনরায় PR ওপেন করা এড়াতে পারবে;
3. পরবর্তী রিরানের সময় মার্জ কনফ্লিক্ট বা সেমান্টিক ভাঙন শূন্যে নামিয়ে আনতে পারবে।

### সমাধান ৩: High-Risk ফাইল-স্কোপড সেমান্টিক ভেরিফায়ার (`scripts/ci/ai_semantic_pr_verifier.py`)
- `get_diff_text(risky_files, pr_number)` এখন মাল্টি-ফাইল PR থেকে কেবল `HIGH_RISK_PATTERNS`-এ মেলা ফাইলগুলোর `diff --git` চাঙ্ক এক্সট্র্যাক্ট করে। ফলে বড় টেস্ট সুইট বা নন-সিকিউরিটি রিফ্যাক্টরের কারণে ভুয়া `DIFF_CHAR_LIMIT` রিজেকশন চিরতরে বন্ধ হয়েছে।

### সমাধান ৪: নির্ভুল SHA-ভিত্তিক ব্রাঞ্চ অটো-আপডেট ও স্বয়ংক্রিয় WAITING ওয়েক-আপ (`.github/workflows/unified-pipeline.yml`)
- `auto-update-open-prs` জব এখন কেবল `mergeStateStatus == "BEHIND"`-এর ওপর নির্ভর না করে প্রতিটি নন-কনফ্লিক্টিং খোলা PR-এর জন্য `repos/{repo}/compare/{headRefOid}...main` (`ahead_by > 0`) যাচাই করে ৩ বার রিট্রাইসহ আপডেট করে।
- পাশাপাশি `apply_manual_rank_overrides()`-এ র‍্যাঙ্ক কম্প্যাকশন ইনভার্সন ফিক্স করা হয়েছে, যাতে Rank-1 মার্জ হওয়ার পর `[rank-2, rank-3, rank-4]` সবসময় ক্রম বজায় রেখে `[rank-1, rank-2, rank-3]` হয় (শেষের PR কখনোই র‍্যাপ-অ্যারাউন্ড হয়ে Rank-1-এ লাফিয়ে যায় না)।
- `_pr_live_meta()`-তে GitHub-এর সাময়িক `mergeable == "UNKNOWN"` রেস-উইন্ডোর জন্য অটো-পোলিং রিট্রাই এবং `--wake-waiting` যুক্ত করা হয়েছে — যাতে কোনো উচ্চ-র‍্যাঙ্কের PR মার্জ হলে কিংবা মাঝপথে Tier-1 ফেইল করলে (`cancel-on-tier1-fail`), পেছনে `WAITING` অবস্থায় থাকা পরবর্তী যোগ্য PR স্বয়ংক্রিয়ভাবে রিরান হয়ে অটো-মার্জ হতে পারে।

---

## ৪. মাল্টি-এজেন্ট স্ট্যান্ডার্ড অপারেটিং প্রোটোকল (Agent SOP — শূন্য রিরান ফেইলিউর চেকলিস্ট)

ভবিষ্যতে যেকোনো এজেন্ট কাজ শুরু ও PR সাবমিট করার সময় নিচের ৬-ধাপের প্রোটোকল অনুসরণ করলে রিরান বা মার্জে কোনো সমস্যা হবে না:

1. **ধাপ ১ — লাইভ ফ্লাইট-ডেক স্ক্যান (কাজ শুরুর আগে):**
   - `git fetch origin main` চালিয়ে সর্বশেষ `origin/main` থেকে কাজ শুরু করুন।
   - `python3 scripts/ci/sync_pr_queue_labels.py --live-queue --flight-deck --files <target_files>` চালিয়ে দেখুন অন্য কোনো খোলা PR ওই ফাইলগুলোতে কাজ করছে কি না।
2. **ধাপ ২ — অ্যাটমিক ইস্যু ক্লেইম যাচাই:**
   - `GH_REPO=Supremeai-bd/supremeai bash scripts/ops/atomic_claim.sh claim <ISSUE> <AGENT_ID>` দিয়ে নিশ্চিত হোন অন্য এজেন্ট ইস্যুটি ইতিমধ্যে নিচ্ছে না।
3. **ধাপ ৩ — লাইন-এন্ডিং (CRLF বনাম LF) সংরক্ষণ (অত্যন্ত গুরুত্বপূর্ণ):**
   - রিপোজিটরির `.github/workflows/*.yml` এবং বহু `.ts`/`.py` ফাইল CRLF (`\r\n`) ফরম্যাটে রয়েছে। ফাইল রাইট করার সময় মূল ফাইলের লাইন-এন্ডিং অক্ষুণ্ণ রাখুন (`newline=""` বা বাইট-লেভেল রিপ্লেসমেন্ট), যাতে ১ লাইনের পরিবর্তনে ১০০০ লাইনের নকল ডিফ তৈরি না হয়।
4. **ধাপ ৪ — সম্পূর্ণ কলার গ্রাফ ও অ্যানোটেশন যাচাই:**
   - কোনো ক্লাস বা ইনাম রিনেম করলে `grep -rn "<OldName>" core/ gateway/ browser/ scripts/ tests/` চালিয়ে সব কলার আপডেট করুন এবং প্রয়োজন হলে ব্যাকওয়ার্ড-কম্প্যাট রি-এক্সপোর্ট রাখুন।
   - MCP কন্ট্রোল প্লেনে নতুন `server.tool(...)` যোগ করলে অবশ্যই ৪র্থ আর্গুমেন্টে `{ readOnlyHint, destructiveHint }` অ্যানোটেশন এবং শুরুতে `requireAgentOrAbove()` / `assertSupabaseToolAccess()` যোগ করুন।
5. **ধাপ ৫ — লোকাল প্রি-সাবমিট ভেরিফিকেশন গেট:**
   - `python3 scripts/ci/run_all_guards.py --fast`
   - `PYTHONPATH=.:core pytest -q <touched_test_files> tests/ci/`
   - MCP পরিবর্তন থাকলে: `npm --prefix infrastructure/mcp-control-plane run typecheck && npm --prefix infrastructure/mcp-control-plane run test:annotations-floor`
6. **ধাপ ৬ — পূর্ণাঙ্গ PR বডি (`pr_preflight_guard.py` কমপ্লায়েন্স):**
   - প্রতিটি PR বডিতে স্পষ্ট `Fixes #<N>` / `Refs #<N>`, `## Reflection Evidence` (`why` এবং `alternatives_rejected`), এবং বাস্তব লোকাল টেস্ট আউটপুট যুক্ত করুন।
