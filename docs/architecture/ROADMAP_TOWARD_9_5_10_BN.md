# SupremeAI Roadmap — 9.5–10/10-এর দিকে (measured baseline থেকে)

> বাংলা দলিল। Baseline: `main` @ `bf25ec00` (2026-12-27) — সব সংখ্যা সরাসরি মাপা,
> অনুমান নয়। দর্শন অপরিবর্তিত: **যা মাপা যায়, তাই ratchet করা হয়** (guardian,
> guard-inventory, golden floors, known-red baseline — একই প্যাটার্ন সব জায়গায়)।

## 1. Baseline snapshot (মাপা সংখ্যা)

| মেট্রিক | বর্তমান মান | উৎস |
|---|---|---|
| Tracked files | 6,252 (public-mirror 1,388 বাদে ~4,864) | `git ls-files` |
| Python LOC (non-test) | ~482K (3,730 files) | tracked scan |
| Test functions / files | 16,298 / 1,525 | `def test_` গণনা |
| Architecture guardian | 2,171 modules · 5,719 edges · **99.4% reachable** (12 unreachable) | `architecture_gap_guardian --check` ✅ |
| Guard inventory | 155 wired · 16 frozen orphan (reason সহ) | `guard_inventory --check` ✅ |
| Ruff (full repo) | **4,149 findings** (2,498 auto-fixable) | `ruff check . --statistics` |
| TODO-like markers | মাত্র 122 | tracked scan |
| Files > 1000 lines | 38 (2000+ মাত্র 1) | tracked scan |
| Golden eval cases | 99 (route 46 · dynamic_plan 18 · outcome 12 · goal 11 · semantic 12) | `config/brain_golden_evals.jsonl` |
| Distill traces | 324 seed = 324 SFT samples | `infra/tiny-brain-distill/` |
| `.env.example` keys | 797 → 594 used, 7 test/docs-only, **196 unused-everywhere** | `dead_env_report` (Part 6) |
| Workflows | 18 (CI/CD, 7 nightly reusable, AI review, mirrors) | `.github/workflows/` |
| Preflight boundary guard | ❌ FAIL (chronic — surface registry সিদ্ধান্ত বাকি) | PR #2860–#2866-এ একই disclosure |

**Rating (2026-12-27):** Architecture 8.5 · Testing 9 · CI/CD 9 · Tiny Brain 8 ·
Cost 9 · Docs 8.5 · Operability 7.5 · Hygiene 7 · Security 6.5 · Code Quality 6 ·
**Overall ≈ 8/10**

## 2. North-star metrics (9.5 = এই সংখ্যাগুলো; 10 = asymptote)

| Category | আজ | 9.5-এর মেট্রিক | 10-এর দিক (asymptote) |
|---|---|---|---|
| Architecture | 99.4% reachable, 12 unreachable | ≥99.8%, ≤3 frozen, নতুন module-এ reachability gate | 0 frozen orphan |
| Testing | 16.3K tests, known-red debt | Diff-coverage gate ≥80%, known-red baseline মাসে মাসে shrink | Full-suite PR-time (impact-selected) |
| CI/CD | 18 workflows, queue lane | p50 PR CI ≤ 8 min, orphan run = 0 | Predictive shard balance |
| Tiny Brain | Golden 99, triage shadow, LoRA dry-run | GATE: agreement ≥0.85, close_recall ≥0.90 (30 দিন) | Adapter v2+, panel gating default |
| Cost | Free-tier prod, spend meter | $/1k requests −30% (Sentry+cache+downgrade measurement সহ) | Per-tenant budget forecast ±10% |
| Docs | 259 md, auto-regen | Dangling doc-ref = 0, প্রতি package-এ এক পৃষ্ঠার contract | Docs-as-code generated from graph |
| Operability | Health/SLO আংশিক, Sentry 100% | Sentry 0.1 live, SLO dashboard, alert drill quarterly | Error-budget policy auto-action |
| Hygiene | 196 dead env keys | Unused < 10, register count ↓ চলমান | `.env.example` config SSOT থেকে generated |
| Security | Scanners ✅, boundary ❌ chronic | Boundary gate 30 দিন সবুজ, dead key = 0 | Continuous verification (zero standing red) |
| Code Quality | Ruff 4,149 | Ruff ≤ 200, কোনো file >2000 নয়, top-10 <1200 | Ruff = 0 (ratchet baseline সহ) |

## 3. Phase plan

### Phase 0 — Quick wins (এখনই, বেশিরভাগ তৈরি আছে) · Effort: S
1. **Part 5 (#2866) merge** — এক file বাকি (`problem_solving_sft.jsonl`, owner push; PR-এ নির্দেশনা আছে)।
2. **Part 6 (#2871) merge + flags on** — Sentry 0.1 (default-ই নতুন আচরণ), budget-downgrade ও image-cache shadow measurement-এর পর ON।
3. **Dead-env-এর inventory ফাঁদ এড়ানো** — Part 6-এর `dead_env_report.py`-also guard inventory-তে orphan হবে, #2860 fix-এর একই প্যাটার্নে (`--self-test` wiring) এখনই করে রাখা।
4. **Review approval** — distill `review_report.json` এখন `pending_owner_review`; owner re-review → LoRA dry-run gate পাসের প্রস্তুতি।

### Phase 1 — Debt burn-down + Security সিদ্ধান্ত · Effort: M (Q1–Q2 2027)
5. **Boundary surface সিদ্ধান্ত (Security-এর একমাত্র ব্লকার)** — admin-এর PR দিয়ে surface registry সম্প্রসারণ, অথবা flagged paths PR-scope থেকে বাদ দেওয়ার নীতি স্পষ্ট করা। লক্ষ্য: preflight guard "সব PR-এ লাল" থেকে "নিয়ম মেনে চললে সবুজ"-এ। *(owner সিদ্ধান্ত)*
6. **Ruff burn-down themed PR-এ** — rule অনুযায়ী ব্যাচ (I001 imports 1,221 → RUF100 356 → F401 259 → বাকি), directory অনুযায়ী (apps/core আগে)। CI-তে **ruff count ratchet** যোগ: baseline JSON যেটা শুধু কমতে পারে (golden-floor প্যাটার্ন)।
7. **Dead-env purge** — 196 unused থেকে শুরু: Infisical-এ key আছে কিনা যাচাই করে batch purge (Part 6 report দিয়ে)। বাকি test/docs-only 7টি documented reason সহ রাখা।
8. **God-file split (top 5)** — `gateway/service/app.py` (1658), `gateway/main.py` (1561), `sync_pr_queue_labels.py` (1505), `mcp_github_cicd.py` (1495), `config_validator.py` (1435) — বিদ্যমান seams ধরে ভাঙা, behavior-preserving refactoring test সহ।

### Phase 2 — Structural upgrades · Effort: L (Q2–Q3 2027)
9. **Impact-based test selection** — Part 1-এর AST repo-map দিয়ে changed files-এর import-closure বের করে শুধু প্রভাবিত tests চালানো (CI minutes ↓, full-suite nightly-তেই)। Guardian-এর graph ইতিমধ্যে আছে — পুনঃব্যবহার।
10. **Diff-coverage gate** — changed lines-এ coverage ≥80% (নতুন code-এর জন্য); legacy coverage মাপা নয়, ঢালু করা নয় — নতুনটাই মানদণ্ড।
11. **Tiny Brain LoRA v1** — owner approval-এর পর spot/cheap tier-এ একবার training; acceptance = held-out golden (eval split) -এ rules-v1-কে হারানো। Pass হলে adapter flag-gated rollout, shadow agreement GATE (0.85/0.90) ধারাবাহিক 30 দিন হলে **panel gating চালু** (#2 idea — তখনই, আগে নয়)।
12. **Operability dashboard** — spend_meter + telemetry (Part 4 redaction সহ) থেকে SLO/error-budget view; Sentry 0.1-এর পর cost/alert যাচাই; quarterly alert drill (PagerDuty routing test)।
13. **Guardian frozen orphan শূন্যের দিকে** — 12টি unreachable module-এর প্রতিটা: wire অথবা delete (baseline entry হলো অস্থায়ী ঋণ, সুদ হলো প্রতি PR-এ যাচাই)।

### Phase 3 — Excellence verification · Effort: M (Q4 2027)
14. **9.5 audit** — এই দলিলের north-star টেবিল প্রতিটা সংখ্যা দিয়ে যাচাই; যেখানে ঘাটতি, সেখানে পরের বছরের Phase 0 হিসেবে আবার সাজানো।
15. **Chaos/game-day** — nightly chaos arm ইতিমধ্যে আছে; quarterly-তে live drill (breaker, failover, queue re-arm) রেকর্ড সহ।
16. **10-এর সংজ্ঞা** — 10/10 মানে "ত্রুটিহীন" নয়; মানে **সব standing red শূন্য** (boundary, ruff baseline, dead env, frozen orphan, known-red) এবং প্রতিটা নতুন কাজ ratchet-এর ভেতর দিয়ে যাওয়া।

## 4. Category deep-dive (gap → steps → exit criteria)

### Architecture 8.5 → 9.5
- Gap: 12 frozen unreachable; `apps/core` gravity-well (424K LOC); duplicate basenames (`models.py` ×12 — বিভ্রান্তি সম্ভাবনা)।
- Steps: Phase 2.13 (wire-or-delete); duplicate-basename-এর ক্ষেত্রে domain-qualified rename (`knowledge/models.py` স্টাইলে); নতুন package-এ guardian category gate (production_orphan নতুন হলে PR লাল — ইতিমধ্যে আছে, কঠোর করা)।
- Exit: reachable ≥99.8% · frozen ≤3 · dup-basename (init বাদে) অর্ধেক।

### Testing 9 → 9.5
- Gap: full-suite COVID — PR-এ আংশিক, nightly-তে পুরো; known-red baseline ঋণ।
- Steps: Phase 2.9 impact-selection; 2.10 diff-coverage; known-red প্রতি মাসে shrink (nightly_red_issue-এর সংখ্যা = KPI; বাড়লে Phase 1-এর মতো আলাদা burn PR)।
- Exit: diff-coverage ≥80% gate live · known-red 30 দিনে ↓ কমপক্ষে 20% · flaky rate dashboard।

### CI/CD 9 → 9.5
- Gap: giant ops-maintenance; cancellation noise; p50 duration অমাপা।
- Steps: duration p50/p95 মাপা (workflow summary artifacts থেকে); shard rebalance data দিয়ে; local-PC self-hosted runner-এর usage বাড়ানো (সবচেয়ে সস্তা minutes); stuck-run auto-cancel যাচাই।
- Exit: p50 PR CI ≤8 min · cancelled-run rate ↓ · minutes/মাস রিপোর্ট।

### Tiny Brain 8 → 9.5
- Gap: golden 99 (ভালো) কিন্তু LoRA dry-run-এ; triage shadow agreement GATE-এর নিচে কিনা অমাপা (panel dead keys-এর কারণে label quality-ও প্রশ্নে)।
- Steps: Phase 0.4 approval → 2.11 LoRA v1 → GATE পাসে panel gating; dead panel keys rotation (Security 5.2-এর সাথে একই কাজ); golden floors প্রতি quarter-এ বাড়ানো (trajectory category-এর মতো — Part 5 প্যাটার্ন)।
- Exit: GATE 30 দিন পাস · adapter held-out golden-এ rules-এর ≥ সমান · panel gating-এ প্রতি PR-এ LLM call −70% (clear tier)।

### Cost 9 → 9.5
- Gap: Sentry 100% (Part 6 ঠিক করবে); panel প্রতি PR-এ; budget-downgrade তৈরি কিন্তু OFF।
- Steps: Phase 0.2 flags; shadow 2 সপ্তাহ → downgrade ON; $/1k-requests মাসিক trend (spend_meter data থেকে, নতুন infra লাগবে না)।
- Exit: cost/1k −30% vs 2026-12 baseline · 80% budget alert live।

### Documentation 8.5 → 9.5
- Gap: discoverability (259 md); stale-ref সম্ভাবনা।
- Steps: guardian dangling-reference চেক doc-এর link-এও (module path mention যাচাই); প্রতি `apps/core` subpackage-এ এক পৃষ্ঠা contract (entrypoint, owned invariants) — auto-regen INDEX-এর সাথে।
- Exit: dangling doc-ref = 0 (guardian-এ অন্তর্ভুক্ত) · contract coverage 100% packages।

### Operability 7.5 → 9.5 *(সবচেয়ে বড় লাফ)*
- Gap: Sentry cost-config; SLO view নেই; Render free spin-down-এর cold-start অমাপা; alert drill নেই।
- Steps: Phase 0.2 (Sentry); 2.12 dashboard; keep-warm pinger-এর hit-rate মাপা; quarterly drill + runbook link প্রতিটা alert-এ।
- Exit: SLO dashboard live · MTTR মাপা যায় · drill quarterly সম্পন্ন · alert-noise ↓।

### Hygiene 7 → 9.5
- Gap: 196 dead env keys; mirror duplicate (by design — parity gate আছে, রাখা), register 16 frozen (↓ চলমান)।
- Steps: Phase 1.7 purge; `.env.example` কে config-fields SSOT থেকে generate (auto-sync ইতিমধ্যে আংশিক — পূর্ণ করা)।
- Exit: unused <10 · frozen register ≤8 ↓ · repo size guard সবুজ ধারাবাহিক।

### Security 6.5 → 9.5 *(সিদ্ধান্ত-নির্ভর)*
- Gap: boundary guard chronic FAIL (#1 ব্লকার); dead provider keys; Sentry 100% (data volume)।
- Steps: Phase 1.5 সিদ্ধান্ত → registry PR; key rotation drill + panel-log-এ dead-key alert; OSV age-SLA (new-only থেকে "পুরনো critical = FAIL") policy সিদ্ধান্ত সহ।
- Exit: preflight 30 দিন সবুজ · dead key log-এ 0 · critical vuln age >30d = 0।

### Code Quality 6 → 9.5
- Gap: ruff 4,149 (legacy), god files 38× >1000।
- Steps: Phase 1.6 ruff ratchet + themed batches; 1.8 god-file split; BLE001/F401 manual batches-এ সতর্কতা (blind except গুলো আগে review — silent-failure doctrine-এর সাথে সাংঘর্ষিক জায়গা থাকলে আলাদা issue)।
- Exit: ruff ≤200 ও ratchet-enforced · >2000 lines = 0 · top-10 file <1200 lines।

## 5. Dependency map (কোনটা কোনটার আগে)

```
Boundary সিদ্ধান্ত (owner) ──► Security 9.5 পুরোটাই এর ওপর দাঁড়িয়ে
Part 5 SFT push (owner) ──► #2866 সবুজ ──► Part 6 merge ──► flags on ──► Cost 9.5 মাপা যায়
Review approval (owner) ──► LoRA v1 ──► golden acceptance ──► Panel gating (#2)
Dead-env purge ──► Hygiene 9.5 + Security surface ছোট
Ruff ratchet ──► Code Quality 9.5 (gate ছাড়া burn-down টিকবে না)
Repo-map (Part 1) ──► Impact test selection ──► CI/CD 9.5
```

## 6. কী করা হবে না (YAGNI সুরক্ষা)

- Wholesale framework migration, monorepo ভাঙা, paid observability/APM কেনা — free-tier stack-ই যথেষ্ট প্রমাণিত; টাকা খরচের আগে মাপা ঘাটতি দেখাতে হবে।
- Coverage শতাংশের জন্য test লেখা — diff-coverage নতুন code-এ, legacy-তে নয়।
- 10/10-এর তাড়নায় ratchet শিথিল করা — বিপরীত: ratchet-ই 9.5-এর প্রমাণ।

---
*পরবর্তী আপডেট: প্রতি quarter-এ এই দলিলের north-star টেবিল নতুন সংখ্যা দিয়ে হালনাগাদ করা হবে; সংখ্যা না বদলালে rating বদলায় না।*
