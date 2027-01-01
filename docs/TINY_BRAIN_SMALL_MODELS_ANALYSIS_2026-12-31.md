# Tiny Brain-এ ছোট মডেল যোগ করা — HF small-model analysis (2026-12-31)

**প্রশ্ন:** HF-এর সবচেয়ে ছোট মডেলগুলো (`sort=least_params`) থেকে কোনগুলো আমাদের Tiny AI Brain-এ যোগ করা যায়, আর কীভাবে "best model-এর মতো" করা যায়?

**ছোট উত্তর:** একটা বড় মডেল বসিয়ে নয় — Tiny Brain এমনিতেই একটা *system* (deterministic planner + ছোট LLM + encoder + NB)। লাভ হবে তিন জায়গায়: (১) planner LLM-এ **Qwen3-0.6B**-কে Stage-2 compare-এ ঢোকানো, (২) বাংলা-র জন্য semantic encoder-এ **multilingual-e5-small** (বা MiniLM fine-tune), (৩) জেতা মডেলকে teacher traces দিয়ে LoRA distill করে Q4 GGUF আকারে 512MB Space-এ বসানো। Screenshot-এর trending মডেলগুলোর (MiniCPM-o 36B, Qwen4-35B-A3B, MAGI-2 482B, TinyASR, neutts) কোনোটাই আমাদের কোনো role-এ বসবে না — হয় আকারে 10–1000 গুণ বড়, নয়তো ASR/TTS-এর মতো অপ্রাসঙ্গিক task-এর।

---

## 1. আমাদের Tiny Brain আসলে কী (role map)

| Role | বর্তমান বাস্তবতা | কোথায় |
|---|---|---|
| Deterministic intake/routing/planning | `router`, `brain_dynamic_planner`, `brain_semantic_planner` — golden_eval দিয়ে freeze করা (categories: multilingual bn/bn-Latn/en, compositional, clarification, abstain, outcome, semantic, trajectory; মোট floor 57 কেস) | `apps/core/services/brain/` |
| LLM planner (সার্ভিং) | HF Space (`infra/hf-tiny-brain-space/app.py`): transformers + LoRA adapter, env `TINY_BRAIN_BASE_MODEL` (default এখনো `Qwen/Qwen2.5-0.5B-Instruct`)। **512MB RAM সীমা** — তাই production পথ: Q4 GGUF → LoRA retrain → adapter → flip | Space + `compare_stage2_models.py` |
| Stage-2 compare harness | `infra/tiny-brain-distill/compare_stage2_models.py`: dynamic_plan golden কেসে (workflow `limit` default = সব কেস) greedy 320 token, strict JSON contract, মাপে planned / parse_fail / leaked_steps। Workflow input-এ **সর্বোচ্চ ২ candidate, ≤1B** | Colab T4 / CPU fallback |
| Semantic encoder | `all-MiniLM-L6-v2` (22.7M, 384-dim, **EN-only**), fastembed ONNX ~23MB, default OFF, env `SUPREMEAI_BRAIN_MINILM_MODEL` দিয়ে বদলানো যায় (fine-tuned `nj.../tiny-brain-minilm` পথ docstring-এই আছে), fallback lexical Jaccard | `semantic_encoder.py` |
| Reranker | `ms-marco-MiniLM-L6-v2` cross-encoder (EN) | একই ফাইল |
| NB triage | mined PR reviews দিয়ে Naive Bayes train + shadow report (dataset refresh) | `train_brain_pr_triage.py` |
| Teacher traces | `generate_teacher_traces.py` + domain knowledge JSON (coding_ops, infra_ops, security, repo_ops, banglish_intent…) → `problem_solving_sft.jsonl` | distill dir |

**Live প্রমাণ (compare script-এর মন্তব্য):** Qwen2.5-0.5B-Instruct planned **0/25**, parse_fail 12/25 — format floor-এর নিচে, তাই repo আগেই Qwen3.5-0.8B-এ focus নিয়েছে (DEFAULT_MODELS)। অর্থাৎ planner slot-এ "আরো ভালো ছোট মডেল" খোঁজাটা নতুন ধারণা নয় — compare harness তৈরি আছেই, শুধু candidate list বাড়াতে হবে।

## 2. HF যাচাই-করা candidate গুলো (role অনুযায়ী)

### A. Planner LLM (≤1B, 512MB-এ Q4 GGUF বসতে হবে)

| মডেল | Params | License | Downloads | রায় |
|---|---|---|---|---|
| **Qwen/Qwen3-0.6B** | 0.6B | Apache-2.0 ✅ | 8.8M | **Top pick।** Qwen3 পরিবারের instruction-following শক্তিশালী, chat template-এ thinking toggle (`enable_thinking=false` → শুধু JSON, tokens বাঁচে), Q4 GGUF ≈0.38GB (repo-র সূত্র: params×0.5B + overhead) — 512MB-এ 0.8B-এর (0.50GB) চেয়ে বেশি headroom। Ecosystem বড় (GGUF quant প্রচুর) |
| Qwen/Qwen3.5-0.8B | 0.8B | Apache-2.0 ✅ | — | Incumbent focus; compare-এ slot 2 হিসেবে থাকুক। Q4 ≈0.50GB — সীমার গায়ে গায়ে |
| HuggingFaceTB/SmolLM2-360M-Instruct | 362M (যাচাইকৃত) | Apache-2.0 ✅ | 225k | আকারে সবচেয়ে নিরাপদ (ONNX Q4 ফাইল repo-তেই আছে) — কিন্তু **EN-only** (language: `["en"]`)। bn/bn-Latn কেসে হারার ঝুঁকি বেশি; control/baseline হিসেবে compare-এ রাখা যায়, planner হিসেবে নেওয়ার আগে multilingual কেসে প্রমাণ লাগবে |
| google/gemma-3-1b-it | 1.0B (যাচাইকৃত 999.9M, BF16 ফাইল 2GB) | **Gemma license** ⚠️ (Apache নয়, manual-gated) | 169k | এড়িয়ে চলুন: license redistribution শর্ত + Q4 আকার ~0.65GB সম্ভবত 512MB gate-ই পার হবে না |
| Qwen/Qwen2.5-0.5B-Instruct | 0.5B | Apache-2.0 | — | বর্তমান baseline; live compare-এ 0/25 planned — শুধু তুলনার মানদণ্ড হিসেবে রাখুন, production-এ নয় |

> **সঙ্গে সঙ্গে করা যায়:** workflow-এ কোনো code change লাগবে না — `candidate_models` input-এ দুটো slot-এ `"Qwen/Qwen3-0.6B,Qwen/Qwen3.5-0.8B"` দিয়ে একটা compare dispatch চালালেই harness দুটোকেই একই dynamic_plan কেসে মাপবে (planned / parse_fail / leaked_steps)। শুধু `GGUF_Q4_SIZES_GB` dict-এ Qwen3-0.6B-এর entry যোগ করলে size gate-ও দেখা যাবে।

**সতর্কতা (planner):** Qwen3-এর thinking mode চালু থাকলে মডেল `<think>...</think>` ব্লক দিতে পারে — compare script ইতিমধ্যে think strip করে, কিন্তু serving-এ latency/token খরচ বাড়ে। `/no_think` (enable_thinking=false) দিয়ে চালানোই planner-এর জন্য ঠিক, কারণ আমাদের contract হলো "শুধু JSON, সর্বোচ্চ ৮ step, gated হলে steps=[]"।

### B. Semantic encoder (সবচেয়ে বড় লাভ এখানে — বাংলা ফাঁক)

বর্তমান MiniLM-L6-v2 **EN-only**: বাংলা goal-এর semantic recall lexical fallback-এ পড়ে থাকে। যাচাইকৃত বিকল্প:

| মডেল | Params/Dim | License | bn? | রায় |
|---|---|---|---|---|
| **intfloat/multilingual-e5-small** | 118M / 384-dim | MIT ✅ | ✅ tag-এ `bn` আছে | **সেরা drop-in:** dim 384 = MiniLM-এর সমান (আকৃতি বদলাতে হবে না), 9.5M downloads, ONNX আছে। খরচ: ONNX int8 ~120MB (আনুমানিক) বনাম MiniLM 23MB — planner GGUF-এর সাথে 512MB হিসাব করে বসাতে হবে |
| sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 | 118M / 384-dim | Apache-2.0 | ❌ tag তালিকায় `bn` নেই (hi আছে, 22.3M downloads) | বাংলা script-এ e5-এর চেয়ে দুর্বল হবার কথা; দ্বিতীয় পছন্দ |
| নিজেদের fine-tune (existing পথ) | 23M / 384-dim | নিজেদের | traces দিয়ে শেখানো | **দীর্ঘমেয়াদে সেরা:** `SUPREMEAI_BRAIN_MINILM_MODEL` env আগেই আছে (docstring-এ `nj.../tiny-brain-minilm` উদাহরণ)। banglish_intent knowledge + mined traces দিয়ে MiniLM fine-tune করলে আকার 23MB-ই থাকে, domain+বাংলা দুটোই শেখে |

### C. Reranker
বর্তমান `ms-marco-MiniLM-L6-v2` (EN) ঠিক আছে EN-এর জন্য। Multilingual `mmarco-mMiniLMv2-L12-H384-v1` (118M, Apache) যাচাই করেছি — এরও `bn` নেই, শুধু `hi`। তাই বাংলা rerank-এর লাভ সীমিত; অগ্রাধিকার কম। e5 embedding similarity দিয়েই আপাতত চলবে।

### D. NB triage
NB এখন shadow-তে; encoder-classifier (যেমন distilbert fine-tune) তখনই ভাবুন যখন shadow report-এ NB-র drift দেখা যাবে। আগে নয় — জটিলতা কম রাখাটাই Tiny Brain-এর নীতি।

## 3. "Best model-এর মতো" করার পথ (system-ভাবে)

একক মডেল দিয়ে best হওয়া যায় না — repo-র বিদ্যমান পথটাই ঠিক পথ, শুধু candidate pool বাড়ানো:

1. **Compare-এ candidate যোগ করুন** — `candidate_models="Qwen/Qwen3-0.6B,Qwen/Qwen3.5-0.8B"` (slot 2-এ incumbent)। SmolLM2-360M-কে তৃতীয় control হিসেবে আলাদা run-এ দিতে পারেন। মাপকাঠি আগেরটাই: planned/25, parse_fail≈0, leaked_steps≈0, gated কেসে steps=[]।
2. **জিতলে distill করুন** — জেতা base-এ `train_lora.py` + teacher traces (knowledge JSON গুলো + failure traces) দিয়ে LoRA retrain → Q4 GGUF quantize → 512MB যাচাই → Space env `TINY_BRAIN_BASE_MODEL` flip। Compare script-এর docstring-এ এই পথ হুবহু লেখা আছে।
3. **Encoder-এ বাংলা আনুন** — হয় e5-small (drop-in, dim একই) নয়তো MiniLM fine-tune on traces। `SUPREMEAI_BRAIN_MINILM_MODEL` env ছাড়া code বদলাতে হবে না (dim guard আছে কি না যাচাই করে নিন — দুটোই 384 বলে আকৃতি মিলবে)।
4. **Routing অপরিবর্তিত রাখুন** — abstain/clarification/outcome deterministic planner-ই হ্যান্ডল করে golden-এ freeze করা; LLM শুধু dynamic_plan। "Best" মানে planner-এ format-floor + gate-rule মানা, যেটা compare-ই মাপে।
5. **Quota খেয়াল রাখুন** — compare dispatch বাড়ালে Colab 429 burst আবার আসবে; **#3208-এর retry fix-টা merge করা তাই এই কাজের পূর্বশর্ত** (এখন HITL approval-এর অপেক্ষায়)।

## 4. Screenshot-এর মডেলগুলো কেন নয়
- `TelegramMessenger/TinyASR`, `neuphonic/neutts-mini-1` (37M TTS) — speech task; brain-এ voice role নেই।
- `openbmb/MiniCPM-o-5_5` (36B), `Qwen/Qwen4-35B-A3B` (57B MoE), `sand-ai/MAGI-2` (482B), `inclusionAI/Ling-3.3-flash` (564B) — 512MB Space-এ তো বটেই, Colab free-tier compare-এও (≤1B input বর্ণনা) বসবে না। Trending ≠ আমাদের কাজে লাগবে।

## সূত্র
- HF API যাচাই (2026-12-31): `Qwen/Qwen3-0.6B` (Apache-2.0, 8.8M downloads), `HuggingFaceTB/SmolLM2-360M-Instruct` (361.8M params, Apache-2.0, EN-only, ONNX Q4 siblings), `google/gemma-3-1b-it` (999.9M, license: gemma, gated manual), `intfloat/multilingual-e5-small` (MIT, `bn` tag, 9.5M downloads), `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (117.7M, Apache-2.0, `bn` tag অনুপস্থিত), `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` (117.6M, Apache-2.0, `bn` অনুপস্থিত) — https://huggingface.co/models?sort=least_params
- Repo: `infra/tiny-brain-distill/compare_stage2_models.py`, `apps/core/services/brain/semantic_encoder.py`, `apps/core/services/brain/golden_eval.py`, `.github/workflows/brain-dataset-refresh.yml` (candidate ≤1B, ২ slot), `infra/hf-tiny-brain-space/app.py` (512MB reality)
