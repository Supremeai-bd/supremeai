# কোডবেস Shrink Audit — দাবি যাচাই + পূর্ণ প্রজেক্ট অডিট রিপোর্ট

**তারিখ:** 2026-12-24 · **Scope:** `Supremeai-bd/supremeai` (core) · **Rebase:** core main `2d7ea2cb` → **`d3780129`** (#3106 পর্যন্ত; আগের Phase 1–2 PR #3103 merged `299b0a1a`, follow-up #3106-এ dispatcher token-skip upstream-এই ঠিক করা), public main `6f0a28c` অপরিবর্তিত (#1391 এখনো open PR)। Audit করা হয়েছে core main-এর tracked ফাইলের ওপর (`git ls-files`, untracked PR ফাইল গণনায় নেই)।

**Machine-readable inventories:** `audit_part1.json`, `audit_part1b.json`, `audit_part2.json`, `audit_part2b.json`, `audit_closure.json` (workspace root-এ)।

---

## ১) সারসংক্ষেপ: দাবি বনাম প্রকৃত সংখ্যা

| # | Report-এর দাবি | প্রকৃত (মাপা) | রায় |
|---|---|---|---|
| 1 | Byte-identical duplicate ফাইল **০টি** | **32 groups / 101 files**, extra copies ≈3,829 lines — তবে বেশিরভাগ icons/generated schemas/intentional mirror twins; আসল code-twin: `apps/browser/url_policy.py` ≡ `apps/core/url_policy.py`, `architecture_gap_baseline.json` (infra≡ops), `traces_seed*.jsonl` | প্রায় সঠিক (spirit-এ); strictly 0 নয় |
| 2 | `ops/` স্ক্রিপ্ট **৪৯৪টি** | `ops/**/*.py` = **486**; সব script (.py+.sh+.js) = **514** | আনুমানিক সঠিক |
| 3 | **৩০৭টি** workflow/Makefile-এ সরাসরি কল হয় না | py-তে non-direct = **319** (direct A=167) | সঠিক (approx) |
| 4 | **৭৫টি** প্রায় রেফারেন্সহীন (১২,০৭২ লাইন) | strict no-reference = **31 / 8,073**; graph-closure dead = **33 / 8,759** | **অতিরঞ্জিত ~2.3×** |
| 5 | **৮৭টি** one-off audit/issue/fix (২৬,৫৬১ লাইন) | name-based যাচাইযোগ্য = **40 / 9,205**; এর মধ্যে অনেকগুলোই live A_direct (যেমন `bump_candidate_probe.py`) | unverifiable as stated; নামে মাপলে অর্ধেকের কম |
| 6 | `tests/ci`+`tests/ops`-এ **৬১ ফাইল / ৯,০৭৯ লাইন** non-workflow ops টেস্ট | **42–52 ফাইল / 4,656–6,060 লাইন** (মাপের পদ্ধতিভেদে); এর মধ্যে C-only (সত্যিই dead script) টেস্ট মাত্র **2 ফাইল / 165 লাইন** | **অতিরঞ্জিত ~1.5×**; সবগুলো zero-risk নয় |
| 7 | <50 লাইন ফাইল **২৯১ / ৮,৮৫৪ লাইন**, boilerplate ~২,৪৭৫ | py+front মিলিয়ে **269 / 9,088**; py boilerplate ঠিক **2,453** | সঠিক (approx) ✓ |
| 8 | ১–২ কেসের ফাইল **২৮০টি** | py testfiles (defs≤2, sync-only) = **363** | direction সঠিক, সংখ্যা কম দেখানো |
| 9 | PR/issue-নামের ফাইল **২১২ / ৩৮,০৫১ লাইন** | ফাইলের নামে: `\d{3,}` = **23 / 3,390**; যেকোনো digit = **98 / 15,947** | **unsupported** (সংজ্ঞাভেদে 2–9×); content-এ issue-ref গুনলে বড় হবে, কিন্তু সেটা মোছার মাপকাঠি নয় |
| 10 | Duplicate basename জোড়া **৩৩ (৭০ ফাইল)** | py+front মিলিয়ে **31 groups / 66 files** (py-only 15/30) | সঠিক (approx) ✓ |
| 11 | Shim/legacy টেস্ট **১৭ / ২,২১১ লাইন** | নামে (shim/legacy/compat/backward/deprecated) = **8 / 1,071** | **অতিরঞ্জিত ~2×** |
| 12 | Backward-compat shim **৭৭টি** | strict tiny re-export ≈ প্রায় নেই; broad marker (নাম/docstring-এ legacy/shim) = **207 files / 38,181 lines** (over-inclusive) | সংখ্যা reproducible নয় — marker দেখে batch-delete বিপজ্জনক |
| 13 | মোট test case **১৯,৩১৬**; `tests/ci` বাদে ~**১৭,১০০+** | def-count (sync+async) = **16,700**; `tests/ci` বাদে = **14,583** | ~15–17% অতিরঞ্জিত; collected-with-parametrize হলে কাছাকাছি যেতে পারে — invariant একই পদ্ধতিতে মাপতে হবে |
| 14 | `public-mirror/` front টেস্ট **৩৯৭** | **391** (সব front টেস্ট 427) | সঠিক ✓ |
| 15 | সাশ্রয়: **৪০০–৬০০ ফাইল / ৩০,০০০–৫০,০০০+ লাইন** | সংশোধিত বাস্তবসম্মত: zero-risk **~35–60 ফাইল / ~9–12k লাইন** immediate; merge-ব্যাচে ফাইল সংখ্যা আরও ~150 কমানো সম্ভব (লাইন সাশ্রয় শুধু boilerplate); D2-pool review করলে অতিরিক্ত সম্ভাবনা | লাইন-সাশ্রয় **overstated** |

## ২) প্রকৃত প্রজেক্ট inventory (core main @ d3780129)

| অংশ | ফাইল | লাইন |
|---|---|---|
| Tracked ফাইল মোট | 6,442 | — |
| `ops/**/*.py` | 486 | 142,475 |
| `ops/ci/*.py` | 339 | 96,559 |
| `tests/` (সব .py) | 643 | 100,389 |
| `tests/ci/` | 242 | 35,768 |
| `tests/ops/` | 24 | 1,690 |
| Pytest ফাইল সর্বত্র (`test_*.py`) | 1,546 | 278,819 |
| Frontend টেস্ট (.test./.spec./__tests__) | 427 (public-mirror 391) | 64,749 |
| খালি ফাইল (38টি `__init__.py` সহ) | 42 | — |

**Test case (def-count, sync+async = 16,700):** apps/ 10,135 · tests/ (ci ছাড়া) 3,906 · tests/ci 2,117 · অন্যান্য(infra/tools) 443 · tests/ops 99। Async test function একা 3,393টি — আগের কোনো গণনায় এগুলো বাদ গেলে সংখ্যা কম দেখায়।

## ৩) Category অনুযায়ী সংশোধিত ফলাফল

### Cat-1: ops স্ক্রিপ্ট reference-map (486 py)
- **A_direct (workflow/Makefile/actions-এ সরাসরি) = 167 ফাইল / 55,790 লাইন**
- **B_referenced (manual/apps/ops-cross/config থেকে reference) = 288 / 78,612**
- **C_unref (production reference শূন্য) = 31 / 8,073**
- **Graph-closure dead = 33 / 8,759** — seeds (A ∪ manual ∪ apps ∪ config = 319) থেকে ops→ops graph closure নিলে বাকি 33। C-এর সঙ্গে নতুন 2: `ops/ci/issue_queue_manager.py` (485), `ops/agents/incident_fingerprint.py` (201) — এরা কেবল dead স্ক্রিপ্ট থেকে referenced।
- মাঝখানের ধূসর অঞ্চল বড়: direct/manual/apps/config ছাড়া শুধু অন্য স্ক্রিপ্ট/টেস্ট থেকে referenced = 167 ফাইল / 41,927 লাইন (D2 pool)। **এখানেই আসল ভবিষ্যৎ সাশ্রয় লুকানো, কিন্তু প্রতিটি ফাইলে semantic review লাগবে** (dynamic import/path-string লোড my pattern ধরতে পারে না এমন ঝুঁকি আছে — safety-র জন্য closure পদ্ধতি conservative)।
- সবচেয়ে বড় dead candidate: `ops/advanced_analysis/duplicate_logic_detector.py` (1,302 লাইন, C_unref) — ironically duplication-detector নিজেই dead।
- One-off নামের 40 ফাইলের মধ্যে টপ candidate-গুলো (`bump_candidate_probe`, `llm_key_model_audit`, `apply_cross_repo_patch`…) **live CI-তে চলে** — নাম দেখে retire করা যাবে না; git-history/docstring review ছাড়া one-off তালিকা বিশ্বাসযোগ্য নয়।

### Cat-2: dead-script টেস্ট
- tests/ci+tests/ops থেকে non-direct ops লক্ষ্য করে: **42–52 ফাইল / 4.7–6.1k লাইন** (basename-mention বনাম dotted/path pattern — সম্পূর্ণ pattern-এ 42, কারণ A-target ধরা পড়লে বাদ যায়)।
- কিন্তু **C-only** (সত্যিই dead 33-এর টেস্ট) মাত্র **2 ফাইল / 165 লাইন**। অর্থাৎ Cat-1-এর সঙ্গে একসাথে নিরাপদে যাবে এমন টেস্ট খুব কম; বাকিগুলো B-স্ক্রিপ্টের টেস্ট — B যতদিন আছে, টেস্টও থাকবে। Report-এর "একসাথে বাদ" ধারণা এখানে দুর্বল।

### Cat-3: ছোট টেস্ট ফাইল মার্জ
- <50 লাইন: py 197 ফাইল (6,689 লাইন, boilerplate 2,453) + front ~72 ফাইল ≈ মোট **269 / 9,088** — দাবির কাছাকাছি।
- Merge করলে **ফাইল সংখ্যা** কমবে (~150–200), কিন্তু **লাইন** সাশ্রয় শুধু boilerplate (~2.5k py + front-এ অনুরূপ) — 10–15k লাইন সাশ্রয়ের দাবি এখানে মেলে না। def-count invariant (16,700) বজায় রেখে domain অনুযায়ী মার্জ করলে zero-regression সম্ভব।

### Cat-4: duplicate basename / shim / byte-identical
- Duplicate basename: **31 groups / 66 files** (py+front)। Py 15 groups-এর মধ্যে apps/core↔gateway contract twins (`test_rate_limit_atomic`, `test_task_router`, `test_stream_first_token_timeout`…) ইচ্ছাকৃত parity টেস্ট হতে পারে — content diff করে তবেই মার্জ। Front-এর বেশিরভাগই infra/edge-gateway ↔ public-mirror twins (Rule 10: public-mirror এড়াও)।
- Shim/legacy-নামের টেস্ট মাত্র **8টি**। Compat-shim module দাবির (77) কোনো reproducible মাপ পাওয়া যায়নি — broad marker-এ 207টি বৈধ মডিউলও ধরা পড়ে (docstring-এ "legacy" শব্দ থাকলেই)। Batch-delete নয়; প্রয়োজনে per-file purpose review।
- Byte-identical: 32 groups — icons ও generated schemas বাদে আসল candidate 3টি: `url_policy.py` twin (apps/browser≡apps/core), `architecture_gap_baseline.json` twin (infra≡ops), `traces_seed` twin। মোট extra ≈3,829 লাইন (অর্ধেকের বেশি binary/generated)।

## ৪) সংশোধিত সাশ্রয় অনুমান (zero-regression)

| ব্যাচ | কাজ | ফাইল সাশ্রয় | লাইন সাশ্রয় | ঝুঁকি |
|---|---|---|---|---|
| 0 | Closure harness + def-count baseline (16,700) গঠন | 0 | 0 | শূন্য (শুধু টুলিং) |
| 1 | Closure-dead 33 ops retire + C-only টেস্ট | ~35–40 | ~8.9k | খুব কম (closure proof সহ) |
| 2 | D2-pool (167) থেকে per-domain review করে retire | 20–60 (review-নির্ভর) | 5–20k (সম্ভাব্য, যাচাইসাপেক্ষ) | মাঝারি — ছোট batch + gate |
| 3 | <50-লাইন py টেস্ট domain-মার্জ (197 ফাইল) | ~120–170 | ~2.5k boilerplate | শূন্য (def-count invariant) |
| 4 | url_policy twin + baseline SSOT + py dup-basename review | ~10–20 | ~1–3k | কম |

**Reality check:** Immediate নিরাপদ সাশ্রয় ≈ **35–60 ফাইল / 9–12k লাইন**; মার্জসহ ফাইল-সংখ্যা সাশ্রয় 200± হতে পারে, কিন্তু লাইন সাশ্রয় 30–50k দাবিটি প্রমাণিত নয় — সেটা পেতে হলে D2-pool-এর বড় অংশকে সত্যিই dead প্রমাণ করতে হবে (semantic review ছাড়া সম্ভব নয়)।

## ৫) Zero-regression এক্সিকিউশন প্ল্যান (সংশোধিত)

0. **Harness আগে:** (ক) reference-closure script (seeds = workflows/Makefile/actions + manual_tools + apps-imports + config/AGENTS; graph = ops→ops mentions) — dead-list এর proof; (খ) def-count snapshot ফাইল (total 16,700, excl-ci 14,583) — invariant gate; (গ) প্রতি batch-এ gate: `guard_inventory --check` + `architecture_gap_guardian` + লক্ষ্য pytest subset + coverage baseline অপরিবর্তিত।
1. **Batch-1 (Cat-1∪2):** closure-dead 33 retire + প্রযোজ্য C-only টেস্ট; এক PR-এ সব, feature branch-এ।
2. **Batch-2:** D2-pool domain অনুযায়ী (agents/lib/monitoring/advanced_analysis…) ছোট PR-এ review+retire; dynamic-load সন্দেহ থাকলে রেখে দেওয়া।
3. **Batch-3 (Cat-3):** <50-line py টেস্ট domain ফাইলে মার্জ; shared fixture `conftest.py`-তে; def-count diff = 0 যাচাই।
4. **Batch-4 (Cat-4):** 3টি আসল byte-twin SSOT; 15টি py dup-basename content-diff করে সিদ্ধান্ত; shim শুধু per-file review-এ।
- **Rule 10:** `public-mirror/` (391 front টেস্ট) অপরিবর্তিত — কোনো ব্যাচেই edit নয়।
- Push discipline আগের মতো: feature branch, blob MATCH verify, upstream churn check।

## Appendix A: Closure-dead 33 ops স্ক্রিপ্ট (retire candidate, lines সহ)

`ops/advanced_analysis/duplicate_logic_detector.py` 1302 · `ops/advanced_analysis/importer_graph.py` 1035 · `ops/ci/issue_queue_manager.py` 485 · `ops/ops/auto_doctor.py` 443 · `ops/ci/cache_pressure_policy.py` 415 · `ops/agents/group_taxonomy.py` 323 · `ops/lib/auto_adaptive.py` 297 · `ops/monitoring/free_tier_cloudflare.py` 289 · `ops/agents/task_contract_schema.py` 289 · `ops/agents/issue_fingerprint.py` 289 · `ops/ci/capture_impact_failure.py` 271 · `ops/lib/smart_common.py` 264 · `ops/lib/introspect_checks.py` 245 · `ops/monitoring/free_tier_render.py` 224 · `ops/ci/mirror_parent_linker.py` 215 · `ops/ci/mark_branch_state.py` 211 · `ops/ci/pr_impact_context.py` 207 · `ops/agents/incident_fingerprint.py` 201 · `ops/lib/cloudflare_accounts.py` 198 · `ops/git/auto_sync_main.py` 187 · `ops/ops/teldrive_upload.py` 165 · `ops/ci/cve_guard_common.py` 160 · `ops/ci/label_github_io.py` 149 · `ops/ci/priority_retry_map.py` 145 · `ops/ci/check_ci_failures.py` 135 · `ops/ci/claim_order.py` 119 · `ops/ci/ai_merge_risk_verdict.py` 114 · `ops/ci/semantic_verdict_cache.py` 112 · `ops/ci/_ci_cli_helpers.py` 75 · `ops/ci/_arch_baseline_stamp.py` 60 · `ops/advanced_analysis/ast_scan_common.py` 55 · `ops/lib/adaptive_settings.py` 48 · `ops/ci/pr_title_tag.py` 32 — **মোট 33 ফাইল / 8,759 লাইন**। পূর্ণ তালিকা: সহ-সংযুক্ত `2026-12-30-codebase-shrink-audit-closure.json`।

## Appendix B: পদ্ধতি ও সীমাবদ্ধতা

- Reference pattern: `basename.py`, repo-relative path (`ops/ci/x`), dotted (`ops.ci.x`) — substring match। Dynamic importlib path-load থাকলে slash-pattern ধরে; সম্পূর্ণ dynamic (computed string) ধরতে পারে না → closure conservative (dead কম দেখায়)।
- `_INDEX.md`/generated maps corpus থেকে বাদ (সব স্ক্রিপ্ট অটো-লিস্টেড)।
- Test-case গণনা = `def test_*` (+async) সংজ্ঞা-সংখ্যা; pytest collect (parametrize expansion) নয় — invariant-এর জন্য reproducible পদ্ধতি এটাই।
- One-off/shim শ্রেণিবিন্যাস name-heuristic — semantic সত্যতা নেই; execution-এ per-file review বাধ্যতামূলক ধরা হয়েছে।
- Public repo (`supremeai-public`) এই audit-এর scope-এর বাইরে (thin client); core mirror অংশ (`public-mirror/`) গণনায় আছে কিন্তু edit-scope-এর বাইরে (Rule 10)।
 কিন্তু edit-scope-এর বাইরে (Rule 10)।
