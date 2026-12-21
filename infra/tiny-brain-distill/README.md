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
#    -> traces=93 train=78 val=6 test=9, review_status=pending_owner_review

# 3) Tests
python -m pytest infra/tiny-brain-distill/tests/ -q

# 4) Training entry (dry-run is stdlib-only; --run is review-gated)
python infra/tiny-brain-distill/train_lora.py            # plan + gate status
python infra/tiny-brain-distill/train_lora.py --run      # refuses until review_status=approved
```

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
| `make_seed_traces.py` | golden eval cases + security corpus → `traces_seed.jsonl` (route + dynamic_plan; own corpus, license-safe) |
| `build_trace_dataset.py` | seed → validate → split → `problem_solving_sft.jsonl` + `split_manifest.json` + `review_report.json` |
| `security_knowledge.json` | security-officer surfaces (anti-hacking) — declares `trace_prefix`/`strategy_key`/`verification_reference`; generator input, CI test input, agent/human docs |
| `repo_ops_knowledge.json` | repo-ops steward surfaces (claim/CI/boundary/sync/patch discipline, same shape — multi-corpus by glob `*_knowledge.json`) |
| `tests/test_security_corpus.py` | applicability test over ALL corpora: verify_ref exists, plans == live planner, seed↔SFT↔manifest coverage |
| `traces_seed.jsonl` | 93 committed seed traces (75 route + 18 dynamic_plan, incl. 14 `security:*` + 15 `ops:*`) |
| `problem_solving_sft.jsonl` | 93 SFT samples with inline `split` field (hf-tiny-brain-space convention) |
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

দুটো corpus, একটাই shape (glob `*_knowledge.json` — নতুন corpus যোগ করলে
generator ও test দুটোই স্বয়ংক্রিয়ভাবে ধরে নেয়):

- **`security_knowledge.json`** (14 surfaces, `security:*` / `security:officer`)
  = deep codebase থেকে gathered security/anti-hacking (consent gate, edge
  owner-403, superadmin fail-closed, injection defenders, secret policy,
  claim/collision gates, sync anti-loop, train-lane isolation, manifest
  zones, verified-patch channel…)।
- **`repo_ops_knowledge.json`** (15 surfaces, `ops:*` / `ops:steward`)
  = এজেন্ট-ওয়ার্কস্পেস-থেকে gathered repo-ops/tool-use discipline
  (freshness gate, claim-before-branch, no-skip gaming, rerun-then-fix,
  stale-claim/quota, cross-repo duplicates, boundary/MCP guards, mirror
  parity, reorg ownership, dead-code provenance, secret parity, golden gate,
  byte-exact patch delivery)।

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

## Boundaries (honest)

1. **Seed outcomes are all `success`**: the 60 seed traces are *planning* turns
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
