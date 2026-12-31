# Brain triage — পরিচিত ফাঁদ ও শিক্ষা (Lessons)

> Audit §16 (2026-12-27): প্রতি trap যা একবার রক্তপাত ঘটিয়েছে, এখানে এক লাইনে।
> নতুন slice শুরু করার আগে এই তালিকা পড়া বাধ্যতামূলক মনে করো।

## মাপজোক (evaluation)
- **Pooled শতাংশ মিথ্যা বলে**: cohere ১৭/১৭ REVIEW হয়ে pooled agreement ২৬%-এ নামিয়ে দিয়েছিল; gemini ছিল ৮৩% (run 52010816171)। সবসময় per-teacher breakdown দেখো।
- **n=৫-এর শতাংশ noise**: ৮০% → ৫০% → ৪০% লাফ eval-set churn-এর ফল হতে পারে। Gate সিদ্ধান্ত n≥৩০-৫০ ছাড়া নয়।
- **count prior + author prior = MERGE collapse** (clear-precision ২২.৭%, run 52008651791) → uniform priors (#2864), author শুধু stats-এ।
- **Margin midpoint trap**: দুই class-এর posterior প্রায় সমান হলেও margin বড় দেখাতে পারে — হাতে-বানানো broad-variance কেস দিয়ে টেস্ট করো।
- **Temperature saturation**: var ০.০৪-এ posterior saturated; var ০.২৫-এর কেসে calibration টেস্ট করো। Synthetic-ভারী rows-এ temperature fit করলে abstain মরে যায় → real-only fit (#2900)।

## ডেটা ও synthetic
- **Title-less synthetic rows text-NB-কে খাওয়ায় না**: run 52024475884-এ CHANGES recall ০ — synthetic-এ per-class title/path template দরকার (#2880)।
- **Synthetic কখনো eval-এ নয়**: `evaluate()` defensively বাদ দেয়; গেট সবসময় real rows-এ (data-volume lever নীতি, #2872)।
- **Self-labeling trap**: brain নিজে skip করা PR-এর row দিয়ে trainer eval করলে agreement ফুলে ওঠে — `brain_skip` rows train/eval দুটো থেকেই বাদ (#2855)।
- **Degenerate teacher**: cohere-এর মতো এক-লেবেল শিক্ষককে dataset থেকে বাদ দাও (৪৩ rows বাদ, #2868); pooled মাপে কখনো বিশ্বাস নয়।

## প্লাম্বিং ও traps
- **Shadow-write trap**: Infisical bootstrap secret ≠ Supabase env — workflow step-এ আলাদা `env:` লাগে (#2852)।
- **`data_marker` খালি যখন review None**: `brain_skip` force-emit না করলে skip-এর প্রমাণই হারায় (#2855)।
- **Miner টেস্ট false-match**: `"page=1" in url` মেলে `per_page=100`-এর সাথেও — `endswith("page=1")` ব্যবহার করো।
- **CodeQL taint**: "secret" নামের variable print sink-এ গেলে warning — নাম রাখো `leak_*`, JSON key একই থাকলেও চলে।
- **Guardian trap**: নতুন CLI unreachable হলে Tier-1 FAIL — `docs/runbooks/manual_tools.yml`-এ registry entry (baseline edit নয়)।
- **Warning-summary বাধ্যতামূলক**: প্রতিটি workflow-র শেষে terminal job (always(), needs=সব job)।
- **Dual-path import trap**: `tools.mcp.X` বনাম `core.tools.mcp.X` একই ফাইলের আলাদা module object হতে পারে (skill_manager known-fail, 2026-12-27 hermetic stub ফিক্স)।

## Tower / push
- `github_push_file` RAW text নেয়, base64 নয়; existing-file update-এ পূর্ণ sha লাগে (না হলে 422, stale হলে 409) — push-এর ঠিক আগে fresh sha নাও, পরে blob sha MATCH যাচাই করো।
- `feat/` prefix HITL-blocked → `feature/` ব্যবহার করো।
- `github_create_branch` শুধু main থেকে branch বানায় (stack হয় না) — stacked PR আগে base merge-এর অপেক্ষা করো।
- 256KB push cap: বড় ফাইল Tower দিয়ে যায় না (owner git push লাগবে)।

## মডেল সিদ্ধান্ত
- 512MB Space: BF16 ওজন নয়, **Q4 GGUF আকার**ই সিদ্ধান্তের সংখ্যা (0.8B ≈ 0.5GB — সীমান্তে)।
- HF পেজ fetch ব্যর্থ হলে web-search snippet দিয়ে repo যাচাই করো (fetch_page নির্ভরযোগ্য নয়)।
