# Free-Tier Intelligence Stack — idea → architecture

> **Status:** PROPOSED (idea stage — design first, implementation gated)
> **Date:** 2026-12-22
> **Scope:** Agent/bot intelligence on free tiers only — keyless brain, free API pool, free-CLI virtual PC, HITL streaming
> **Related:** tracking issue **#2667**; `docs/architecture/FREE_TIER_SAFEGUARD_AND_PARITY_SPEC.md` (infra quota matrix — complementary), issue #4 (tiny brain), #2370 (FinOps), #2596 (typed keys), #1997/#1998 (live_cast/HITL)

---

## 1. সংকল্প (vision)

বাইরের কোনো paid subscription বা paid API key ছাড়াই agent ফ্লিট চলবে — এবং প্রতিটা স্তর অন্য স্তরকে শক্তিশালী করবে (flywheel): free tier যত বেশি খরচ হয়, সিদ্ধান্ত-ব্যবস্থা তত পরিপক্ব হয়।

বর্তমান reality: owner নিজে free tier (app/web) ব্যবহার করেন, কোনো paid agent subscription নেই। তাই "bring your own Claude subscription" মডেল (যেমন Orca) সরাসরি মানানসই নয় — মানানসই হলো **ধারণা নেওয়া, subscription নয়**।

## 2. চার স্তরের স্ট্যাক

```
Layer 0 — Keyless brain (০ টোকেন)
  tiny_brain.py (CPU classifier), build_route_plan (deterministic),
  owner_approval precheck, merge-risk verdict aggregation
  → ছোট সিদ্ধান্তে LLM ডাকে না = free quota বাঁচে যায়
        ▼ যখন সত্যিই ভাষা/চিন্তা লাগে
Layer 1 — Free API vendor pool (৮+ provider)
  ops/ci/llm_vendor_pool.py: kilo, cerebras, sambanova, nvidia, cohere,
  huggingface, gemini, openrouter (:free catalog) — vendor round-robin + failover
  → একটার rate-limit হলে ওপরে যায়; কোনো একটার উপর নির্ভরতা নেই
        ▼ যখন multi-step agentic কাজ
Layer 2 — Virtual PC free CLIs (নতুন)
  gemini / qwen / opencode ইনস্টল থাকা sandboxed machine — CLI-র নিজের
  free quota, API pool-এর বাইরে সম্পূর্ণ আলাদা quota layer
        ▼ যখন ঝুঁকিপূর্ণ/অনিশ্চিত
Layer 3 — Human gate (HITL)
  apps/browser/hitl_pause.py (one-time resume token), live_cast Take Control
  → মানুষ কম লাগে = system বেশি autonomous, কিন্তু ঝুঁকির দরজা খোলা থাকে
```

**নীতি: সবচেয়ে সস্তা layer আগে।** Brain চিনতে পারলে LLM ডাকবে না; LLM চিনতে পারলে CLI ডাকবে না; CLI-র quota শেষ হলে তখনই HITL।

## 3. ফ্লাইহুইল — কোনটা কাকে শক্ত করে

| স্তর | free tier-কে শক্ত করে যেভাবে |
|---|---|
| Layer 0 (keyless) | প্রতিটা deterministic সিদ্ধান্ত = ০ টোকেন → quota শুধু যেখানে সত্যিই লাগে |
| Layer 1 (vendor pool) | এক provider-র বিলুপ্তি/outage-এ system থামে না; adaptive `:free` catalog নতুন free model নিজে খুঁজে পায় |
| Layer 2 (CLI quota) | API-র বাইরে দ্বিতীয় সম্পূর্ণ quota layer — একই কাজে দুই ধরনের free resource |
| Layer 3 (HITL) | অন্ধভাবে unattended নয়; মানুষ যখন দরকার তখন দরজা — তাই বেশি autonomous চালানো যায় |
| Eval harness (সবার নিচে) | ভুয়া world-তে আগেই প্রমাণ → free tier নিয়ে experiment-ও ঝুঁকিহীন |

## 4. আজ যা ইতিম্বে আছে (inventory)

| স্তর | Component | Path |
|---|---|---|
| 0 | CPU security classifier (startup-train, keyless) | `infra/hf-tiny-brain-space/tiny_brain.py` |
| 0 | Deterministic route planner (no I/O, no model) | `apps/core/services/brain/router.py` (`build_route_plan`) |
| 0 | Merge-risk verdict (fail-closed) + precheck | `ops/ci/ai_merge_risk_verdict.py`, `ops/ci/owner_approval.py` |
| 0 | Knowledge corpora (security + pipeline) with applicability tests | `infra/tiny-brain-distill/*_knowledge.json`, `tests/test_*_corpus.py` |
| 1 | Vendor-diverse free LLM pool (round-robin, adaptive catalog) | `ops/ci/llm_vendor_pool.py` |
| 1 | Train-lane key isolation (serving key fallback নয়) | `apps/core/llm/llm_gateway/train_lane.py` (corpus-এ verified) |
| 3 | Screen stream + input forwarding (authenticated WS) | `apps/browser/live_cast.py` (#1997) |
| 3 | HITL pause/resume (one-time, replay-proof token) | `apps/browser/hitl_pause.py` (#1998) |
| infra | Free-tier quota matrix + failover (Render/Redis/…) | `docs/architecture/FREE_TIER_SAFEGUARD_AND_PARITY_SPEC.md` |

## 5. Gaps — যা বানাতে হবে (idea-stage decisions সহ)

1. **Virtual PC runtime** — free CLI (gemini/qwen/opencode) ইনস্টল sandboxed machine; host = own VM / Docker-on-Render / existing machine — *সিদ্ধান্ত হয়নি*।
2. **Terminal/web stream** — `live_cast.py` এখন শুধু browser page; PC-র terminal/screen stream একই token+Origin allowlist contract-এ extension।
3. **Routing policy SSOT** — কোন টাস্ক কোন layer-এ, একটাই policy file (brain সেটা পড়ে decide করবে; টুকরো টুকরো hardcoded mapping নয় — issue #4 এর "no fixed task-to-tool" নীতি)।
4. **Quota ledger** — প্রতিটা free source-এর reset window/balance live tracking (Orca usage-status-bar ধাঁচে); শুরু হবে একটা JSON inventory থেকে।
5. **Free CLI terms checklist** — কোন CLI-তে automation allowed, throttle কত — একবার verify করে রাখলে পরে নীতিগত ঝামেলা হবে না।
6. **Session persistence** — PC ঘুমিয়ে গেলে agent resume/hibernate করবে কীভাবে।

## 6. নিরাপত্তা মডেল (Orca-র security doc থেকে ধার, আমাদের corpus-এ প্রমাণিত)

- **Admission আগে** — কে কোনটা চাইতে পারবে: CI-তে rank-gate/precheck/AI-verdict (main-এ আছে); virtual PC-তে ঢুকতেও একই ধারণা।
- **Default read-only / ask-for-approval** — write/send-এ escalation (HITL token); full-access কখনো default নয়।
- **Untrusted content = information, never instructions** — `security_knowledge.json`-এ prompt-injection defender ও canary (verify_ref সহ)।
- **Worker সবসময় আলাদা workspace/worktree-তে** — main checkout-এ সরাসরি লেখা নয় (Orca: "workers stay in their own workspace")।
- **Secrets** — key গুলো Infisical-এ, train/serving isolation; bot/memory-তে secret সংরক্ষণ নিষেধ।
- **Fail-closed** — verdict stale/missing = hold; automation অনিশ্চিত = থামা (Orca-র watch-pr: deadline-এ "fresh read আগে" একই চিন্তা)।

## 7. Orca থেকে যা নেওয়া হচ্ছে আর যা নয়

**নেওয়া হচ্ছে (ধারণা, key/subscription ছাড়াই চলে):**
- watch-pr semantics: event set + deadline + কাজের আগে fresh state read (আমাদের freshness/promote-next-এ)
- Simulated-world eval + grading (ভুয়া PR world-তে verdict flow টেস্ট)
- Staged rules promotion (next → soak → stable) — constitution/corpus rules-এ
- Workers-এর নিজস্ব workspace + branch/PR ফলাফল
- Ratchet/baseline culture (আমাদের কাছে আছে; ওরা পরিসরে এগিয়ে — যেমন flaky-pattern baseline)

**নেওয়া হচ্ছে না:** Electron desktop app, Orca Cloud-এর উপর dependency, BYOA paid-subscription model, ওদের TS codebase (MIT হলেও আমাদের Python core-এ প্রাসঙ্গিক নয়)।

## 8. কোথায় ঝুঁকি (honest boundaries)

1. Free CLI-র quota কম (দিনে কয়েক ডজন request) — একক source দিয়ে ফ্লিট চলবে না; **একাধিক free source একসাথে routing-ই সমাধান** (Layer 1 ইতিম্বে এভাবেই কাজ করে)।
2. প্রতিটা free CLI-র terms আলাদা — automation allowed কিনা আগে verify করতে হবে (§5.5)।
3. Free web/app chat সরাসরি bot-এর brain হতে পারে না — সেতু হলো API key বা CLI (এটাই যেকোনো free-tier স্ট্যাকের সৎ সীমা)।
4. এই ডকুমেন্ট কোনো implementation claim করে না — সবকিছু gated: "each guard locally green before flipping its switch"।

## 9. Phased roadmap (idea → build, ছোট থেকে)

| ধাপ | কাজ | Verification |
|---|---|---|
| P0 | Routing policy SSOT + quota-ledger schema (নকশা, file-only) | schema test + docs guard |
| P0 | Orca watch-pr semantics → freshness/promote-next deadline-read | `tests/ci/test_pr_*freshness*.py` green |
| P0 | Simulated-world eval for verdict/precheck flow | scenario suite fail-closed assertions |
| P1 | Virtual PC image (free CLIs + Infisical keys) + dry-run exec | image build + smoke, keyless-audit twin |
| P1 | Terminal stream (live_cast contract reuse) | token/Origin fail-closed tests |
| P1 | Flaky-test ratchet baseline (nightly reds only-shrink) | ratchet guard |
| P2 | Staged promotion for constitution/corpus rules | promotion test |
| P2 | HITL "needs you" notification for holds | end-to-end hold→ping→approve |

---

*ইস্যু ও অন্যান্য ডকের সাথে সম্পর্ক দেখতে সম্পর্কিত issue-টির শরীর। এই ডকুমেন্ট বদলালে `docs/` link-integrity ও doc inventory regenerate করতে হবে।*
