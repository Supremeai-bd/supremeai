# tiny-brain-distill — Problem-Solving Trace Dataset → SFT/LoRA (issue #4, ladder step 4)

F2 experience writer (#2530 → #2527 → #2514 F2) যে schema-তে turn outcomes লেখে,
সেই schema-তে **Problem-Solving traces** ingest করে offline SFT/LoRA training-এর
জন্য chat-format samples + **source-trace-grouped** train/val/test split তৈরি করে।

## Pipeline

```bash
# 1) Seed traces from the repo's own golden suite (golden gate embedded:
#    any failing case → no seed written, exit 1).
python infra/tiny-brain-distill/make_seed_traces.py

# 2) Validate → grouped split → SFT samples + manifests (stdlib only).
python infra/tiny-brain-distill/build_trace_dataset.py
#    -> traces=302 train=245 val=28 test=29, review_status=pending_owner_review

# 3) Tests
python -m pytest infra/tiny-brain-distill/tests/ -q

# 4) Training entry (dry-run is stdlib-only; --run is review-gated)
python infra/tiny-brain-distill/train_lora.py            # plan + gate status
python infra/tiny-brain-distill/train_lora.py --run      # refuses until review_status=approved
```

## Multi-teacher traces (2026-12-31 plan)

`generate_teacher_traces.py` এখন category group অনুযায়ী goal mine করে —
`planning` (built-in seeds) / `multilingual_bn` (golden eval bn+bn-Latn tasks,
default cap 40) / `security` (`security_knowledge.json` surfaces-এর task)।
প্রতি group-এর gateway model alias আলাদা দেওয়া যায়:
`SUPREMEAI_TEACHER_MODEL_PLANNING` / `_MULTILINGUAL_BN` / `_SECURITY`
(default `auto` = gateway cascade); `--model <alias>` দিলে সব group-এ সেটাই।
প্রতি record-এ `category` + `provenance=gateway_teacher:<alias>` থাকে।

```bash
# কোন teacher কোন group-এ কয়টা goal চালাবে — key ছাড়াই দেখা যায়:
python3 infra/tiny-brain-distill/generate_teacher_traces.py --dry-run
SUPREMEAI_TEACHER_MODEL_SECURITY=<alias> \
python3 infra/tiny-brain-distill/generate_teacher_traces.py --group security
```

`build_trace_dataset.py` flat teacher record গুলো F2 schema-তে normalize করে
(phrase step slugify; অবৈধ record বাদ + `teacher_rejected` গুনে report-এ) —
seed traces-এর সাথে merge হয়ে একই SFT dataset হয় (`by_category` report-এ)।

Student base বাছাই: Stage-2 compare (`brain-dataset-refresh.yml`
workflow_dispatch, `run_stage2_compare=true`,
`candidate_models="Qwen/Qwen3-0.6B,Qwen/Qwen3.5-0.8B"`); winner দিয়ে
`train_lora.py --model <winner>`। Serving: HF Space (`zero-a10g`) এখন
`TINY_BRAIN_ADAPTERS="planner=<repo>,security=<repo>"` allowlist-এ একাধিক
adapter রাখে, request-এ `adapter` নামে বদলানো যায় (অজানা নাম → default;
512MB সীমা শুধু Render-এর `apps/core` brain service-এর, Space-এর নয়)।

## LoRA/SFT run (Colab/Kaggle free GPU — after owner review)

`train_lora.py --run` **refuses to start** while `review_report.json` says
`pending_owner_review` (exit 2). Once the owner flips it to `approved`:

```bash
pip install torch transformers peft trl accelerate datasets
python train_lora.py --run --model Qwen/Qwen2.5-0.5B-Instruct --out ./adapter_out
# -> adapter_out/ (LoRA adapter) + adapter_out/training_report.json
```

- Defaults: LoRA r=8/α=16, 3 epochs, lr 2e-4, seq len 1024 — edit the constants
  in `train_lora.py` for experiments.
- `training_report.json` carries **training metrics only** (train/val loss). It
  makes no planner-behaviour claim: any behaviour claim must pass the
  held-out/golden-suite gate separately (ladder rule).

## Files

| File | What |
|---|---|
| `make_seed_traces.py` | golden eval cases + ALL `*_knowledge.json` corpora + failure intake → `traces_seed.jsonl` (route + dynamic_plan; own corpus, license-safe) |
| `build_trace_dataset.py` | seed → validate → split → `problem_solving_sft.jsonl` + `split_manifest.json` + `review_report.json` |
| `security_knowledge.json` | security-officer surfaces (anti-hacking) — declares `trace_prefix`/`strategy_key`/`verification_reference`; generator input, CI test input, agent/human docs |
| `repo_ops_knowledge.json` | repo-ops steward surfaces (claim/CI/boundary/sync/patch discipline, same shape — multi-corpus by glob `*_knowledge.json`) |
| `pipeline_knowledge.json` | pipeline-operator knowledge surfaces (keyless CI/tool-use, same shape — multi-corpus by glob `*_knowledge.json`) |
| `tests/test_security_corpus.py` | applicability test over ALL corpora: verify_ref exists, plans == live planner, seed↔SFT↔manifest coverage |
| `tests/test_pipeline_corpus.py` | pipeline corpus applicability + seed regen parity + **keyless-training audit** |
| `banglish_intent_knowledge.json` | ১১৫টি বাস্তব Bangla/Banglish user command → routing/planning accuracy (#2689 ∪ #2690 union) |
| `infra_ops_knowledge.json` | Render/Supabase/Postgres/Cloudflare/Infisical/MCP-Tower incident triage |
| `coding_ops_knowledge.json` | bug diagnosis, API debugging, refactor, test-writing, 3-tier verification |
| `tool_use_knowledge.json` | realtime-vs-general routing, free-source research, skill create & tool use |
| `ingest_failure_trace.py` + `failure_traces.jsonl` | failure feedback loop: live-use এ ভুল plan-এর সংশোধিত trace intake (fail-closed) |
| `traces_seed.jsonl` | 302 committed seed traces (284 route + 18 dynamic_plan, incl. 115 `banglish:*` + 28 `infra:*` + 26 `coding:*` + 22 `security:*` + 25 `ops:*` + 12 `tooluse:*` + 10 `pipeline:*`) |
| `problem_solving_sft.jsonl` | 302 SFT samples with inline `split` field (hf-tiny-brain-space convention) |
| `split_manifest.json` | salt, ratios, trace→split map, `leakage_check: pass` |
| `review_report.json` | validation stats, distributions, 5-row preview, `review_status: pending_owner_review` |

## Trace schema (F2 core + dataset extras)

```json
{"trace_id": "golden:<case-id>", "goal": "…", "strategy": {"key": "…", "steps": ["…"]},
 "outcome": "success|failure|partial", "consent_to_learn": true, "verified": false,
 "source_kind": "route|dynamic_plan|export", "provenance": "…",
 "verification": {"kind": "test", "reference": "…"}}
```

- Bounds mirror Brain `ExperienceRecordRequest` / `StrategyExperience`: goal ≤12000,
  strategy key/steps are **bounded identifiers** (no spaces), steps ≤8.
- **`consent_to_learn` must be true** — consentless writes are rejected exactly as
  Brain's endpoint 403s them.
- **`verified` stays false** (F2 writer contract: never fabricates evidence or a
  verifier). `verification` is a provenance annotation of the *test* that checked
  the plan — not a claim that a human or independent inspector verified the turn.

## Knowledge corpora (issue #2373 — knowledge → traces → verify)

সাতটি corpus, একটাই shape (glob `*_knowledge.json` — নতুন corpus যোগ করলে
generator ও test দুটোই স্বয়ংক্রিয়ভাবে ধরে নেয়):

- **`security_knowledge.json`** (22 surfaces, `security:*` / `security:officer`)
  = deep codebase থেকে gathered security/anti-hacking (consent gate, edge
  owner-403, superadmin fail-closed, injection defenders, secret
  policy/vault/logging, claim/collision gates, sync anti-loop, train-lane
  isolation, manifest zones, verified-patch channel, AutoNoguard JIT
  OTP+middleware, hallucination guard, memory consent, scraper injection
  parity, relay kill-switch…)।
- **`repo_ops_knowledge.json`** (25 surfaces, `ops:*` / `ops:steward`)
  = এজেন্ট-ওয়ার্কস্পেস-থেকে gathered repo-ops/tool-use discipline
  (freshness gate, claim-before-branch, no-skip gaming, rerun-then-fix,
  stale-claim/quota, cross-repo duplicates, boundary/MCP guards, mirror
  parity, reorg ownership, dead-code provenance, secret parity, golden gate,
  byte-exact patch delivery, constitution gates, workflow contract,
  template gate, dependency guards, cost/finops guards, retry handler,
  rate-limit quota, work-claim reference, pnpm SSOT)।
- **`pipeline_knowledge.json`** (10 surfaces, `pipeline:*` / `pipeline:operator`)
  = keyless CI/pipeline operator knowledge (#2653)।
- **`banglish_intent_knowledge.json`** (115 surfaces, `banglish:*` / `banglish:intent`)
  = বাস্তব ইউজাররা যেভাবে বাংলা/বাংলিশে command দেয় — "সার্ভার ডাউন চেক করো",
  "লগইন কাজ করছে না ফিক্স করো", "ডেটাবেস ব্যাকআপ নাও" … সবচেয়ে জরুরি
  routing/intent accuracy slice।
- **`infra_ops_knowledge.json`** (28 surfaces, `infra:*` / `infra:triage`)
  = Render deploy fail, Supabase/Postgres error, Cloudflare Edge 5xx,
  Infisical secret sync, MCP Tower health — ধাপে ধাপে incident triage।
- **`coding_ops_knowledge.json`** (26 surfaces, `coding:*` / `coding:ops`)
  = bug diagnosis, API debugging, refactor, test-writing, 3-tier verification।
- **`tool_use_knowledge.json`** (12 surfaces, `tooluse:*` / `tooluse:steward`)
  = internet/realtime data collection, free-source research, skill create &
  tool use, আর general-vs-live routing (সাধারণ প্রশ্নে সরাসরি উত্তর, সাম্প্রতিক
  তথ্যে realtime search সিদ্ধান্ত — মুখস্থ নয়, রাউটিং শেখানো)।

## Failure feedback loop (live use → corrected traces → retrain)

লাইভ ব্যবহারে যেসব প্রম্পটে Tiny Brain **ভুল plan** দেয়:

1. সংশোধিত F2 trace তৈরি করে `ingest_failure_trace.py` দিয়ে
   `failure_traces.jsonl`-এ যোগ করো (fail-closed: `failure:*` trace_id,
   `failure_loop:*` provenance, consent=true, পুরো F2 schema — না হলে reject)।
2. প্রতি **৫০–১০০টা** জমলে `python ingest_failure_trace.py` "ready" দেখায় →
   একই Colab notebook দিয়ে retrain + Hugging Face push
   (`njelitltd/tiny-brain-adapter`)।
3. `make_seed_traces.py` intake-এর traces গুলোও seed-এ merge করে (খালি = no-op)।

Threshold semantics tests: `tests/test_failure_intake.py`।

প্রতিটি entry **multi-use** তিন জায়গায়:

1. **Generator** — `make_seed_traces.py` golden gate-পরে প্রতিটি corpus-এর
   প্রতিটি surface থেকে `<prefix><id>` trace বানায় (যেমন `security:*`,
   `ops:*`); strategy steps সরাসরি live `build_route_plan` থেকে derive
   (হাতে লেখা নয়), provenance `<prefix>_corpus:<id>`,
   `verification.reference` = corpus test (corpus-এর নিজের top-level ফিল্ড)।
2. **CI applicability test** — `tests/test_security_corpus.py` প্রতিটি
   `verify_ref`-এর file existence (+ `.py` syntax) যাচাই করে এবং প্রতিটি
   seed plan আবার planner দিয়ে derive করে match করে (drift = fail closed)।
3. **Docs/agent surface** — knowledge + task + verify_ref এক জায়গায়,
   human/agent উভয়ে পড়ে ব্যবহার করতে পারে।

সততা: security traces-ও F2 সীমা মেনে চলে — `outcome=success` মানে planning
turn contract-পাস (corpus test দিয়ে checked), `verified=false` (কোনো
fabricated turn-verification নয়), `consent_to_learn=true`। `verify_ref`
সবসময় প্রকৃত, রিপোজিটরিতে বিদ্যমান test file — বানানো reference নয়।

Regeneration note: dataset নতুন traces পেলে `review_status` আবার
`pending_owner_review` হয় (সৎ re-lock — নতুন preview owner দেখবেন);
`train_lora --run` সেটা না approve না করা পর্যন্ত বন্ধ থাকে।

## Pipeline-operator corpus (issue #4 — keyless tool-use knowledge → traces → verify)

`pipeline_knowledge.json` = deep codebase থেকে gathered CI/pipeline
tool-use surfaces (early-checks split, fast-lane path-filter, line-budget
ratchet, reporter needs-lock, verdict fail-closed, precheck order,
freshness/rank-1 escape, advisory fail-open, seed regen parity,
keyless training)। প্রতিটি entry security corpus-এর মতোই **তিন-ভাবে
ব্যবহারযোগ্য**:

1. **Generator** — golden gate-পরে `pipeline:<id>` trace; steps সরাসরি
   live `build_route_plan` থেকে, provenance `pipeline_corpus:<id>`,
   `verification.reference` = `tests/test_pipeline_corpus.py`।
2. **CI applicability test** — `tests/test_pipeline_corpus.py`: verify_ref
   existence, planner re-derivation (drift = fail closed), seed↔SFT↔manifest
   coverage, **seed regeneration parity** (fresh rebuild byte-matches
   committed seed) আর **keyless-training audit** (পাঁচটা training script-এ
   LLM SDK import বা `*_API_KEY` env read নেই — বাইরের সব key বন্ধ হলেও
   training path চলতে থাকে; `app.py`-এর provider-health probes বিচ্ছিন্ন)।
3. **Docs/agent surface** — knowledge + task + verify_ref human/agent
   উভয়ের জন্য এক জায়গায়।

CI battery: `config/ci/pr-battery.args`-এ `test_security_corpus.py` ও
`test_pipeline_corpus.py` দুটোই যোগ করা আছে (আগে security test-টা battery-তে
ছিল না — CI-তে কখনো চলত না, এখন fixed)।

## Boundaries (honest)

1. **Seed outcomes are all `success`**: the 88 seed traces are *planning* turns
   verified by the golden suite against frozen contracts — no execution occurs, so
   no execution outcome is claimed. Real `failure`/`partial` turn outcomes arrive
   when F2 experience exports (same schema, `source_kind: "export"`) are ingested.
2. **`outcome_eval` / `goal_contract` golden cases are deliberately not traced**
   — they are contract freezes, not goal→plan problem-solving traces.
3. **Grouping**: split key is `trace_id` (`sha256(salt:trace_id)` → 80/10/10).
   One trace never spans splits (asserted in code and in tests). The salt is part
   of the dataset identity: changing it changes every split.
4. **Review status is honest**: `pending_owner_review` means validation +
   grouped-split checks passed and a 5-row preview is ready for a human to look
   at before any SFT/LoRA run. It does **not** mean a human has reviewed it.
5. **Golden gate**: `make_seed_traces.py` refuses to write a seed while any
   golden case fails (ladder rule: every training step passes the golden suite).
6. Training runs are offline (Colab/Kaggle free GPU per the ladder); execution
   authority stays with the Gateway — a fine-tuned student only proposes plans.

## Training lane budget (#2596 E4 — serving ও brain-train quota চিরকাল আলাদা)

বাংলা: এই pipeline-এর যেকোনো teacher/LLM কল (ভবিষ্যতে live-session trace
বানানো হলেও) অবশ্যই **train lane** দিয়ে যেতে হবে — `LLMGateway.acompletion(...,
lane="train")`। নিয়ম (`apps/core/llm/llm_gateway/train_lane.py`):

- Train কল শুধু `SUPREMEAI_TRAIN_PROVIDER_KEY_<PROVIDER>`
  (বা `SUPREMEAI_TRAIN_<PROVIDER>_API_KEY`) env-এর key পায় — serving pool-এ
  **কখনো fallback নয়**; key নেই মানে সৎ `TrainLaneError`, brain-train থামে।
- প্রতি provider-র নিজের ফিক্সড-উইন্ডো budget (ডিফল্ট ৩০ কল/ঘণ্টা;
  `SUPREMEAI_TRAIN_BUDGET_CALLS` / `SUPREMEAI_TRAIN_BUDGET_WINDOW_S` দিয়ে টিউন)।
  Budget শেষ হলে সৎ deny — ঠিক এই কারণেই brain-train কখনো serving-এর quota
  খেয়ে 429-ধস ফেরাতে পারে না।
- Serving কল (`lane` ছাড়া) আগের মতোই serving pool দেখে — দুই লেনের key/budget
  কখনো মেশে না।

`Refs #4, #2596`
