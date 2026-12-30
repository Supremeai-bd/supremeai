# Tiny AI Brain Audit — দ্রুততর + বুদ্ধিমান করার পথ (manual knowledge injection-সহ)

_তারিখ: ২০২৬-১২-৩০ · Scope: Tiny Brain-এর তিন স্তর — (ক) PR-triage NB (`ops/ci/brain_pr_triage.py`),
(খ) Brain service (`apps/core/services/brain/`, MiniLM semantic encoder + planner),
(গ) Distill program (`infra/tiny-brain-distill/`, LoRA SFT + HF Space)_
_পদ্ধতি: code-path trace + local latency measurement + গত ৩টি dataset refresh-এর মাপা ফলাফল (run #8/#13)_

> **মূল সিদ্ধান্ত:** "Tiny Brain" আসলে **দুটি আলাদা মস্তিষ্ক** — (ক) PR-verdict triage (rules+NB,
> প্রতি PR-এ একবার, মাইক্রোসেকেন্ডে চলে) এবং (খ) task routing/planning brain (service + distill)।
> গতি-বাধা গণনা নয় — **LLM panel call এড়ানো** (triage) এবং **retrieval/planner cost** (service)।
> বুদ্ধির বাধা মডেল নয় — **label ও ডেটা** (triage-এ temporal drift + panel contamination,
> distill-এ owner-review approval আটকে থাকা)। Manual knowledge-এর পাঁচটি চ্যানেল ইতিমধ্যে
> আছে; সবচেয়ে বড় ফাঁক হলো **failure feedback loop-এর শেষ মাইল** (miner-এর 41টি
> brain-disagree trace distill-এ কখনো ঢোকে না — `failure_traces.jsonl` খালি)।

---

## ১. বর্তমান মানচিত্র

### ১ক. Triage brain (`brain_pr_triage.py`, 435 লাইন) — PR review পথে
- `extract_features` → rules `predict` (স্বচ্ছ floor rules) অথবা NB `predict_nb` (Gaussian +
  text-NB hybrid, temperature-calibrated) — `BRAIN_TRIAGE_NB_MODEL` env থাকলেই NB, নইলে rules।
- Panel-skip: `brain_panel_skip_ok` (tier=clear + MERGE + secret নেই + CI clean ইত্যাদি) হলে
  LLM panel বাদ — **এটাই গতি-লাভের একমাত্র লিভার** (নিচে §২)।
- মাপা latency (local, 21-file PR): `extract_features` **0.062 ms**, rules `predict` **0.004 ms** —
  গণনা কার্যত শূন্য। `record_shadow` sync urllib POST (10s timeout, best-effort) review job-এ —
  CI প্রেক্ষিতে অগ্রাহ্য, কিন্তু service পথে হলে thread আটকায়।

### ১খ. Brain service (`services/brain/main.py`, 950 লাইন)
- Endpoints: `/v1/brain/route` (planning), `/outcome/evaluate`, `/experience` (write),
  `/security/assess` — brain-token + আলাদা experience-writer token দিয়ে সুরক্ষিত।
- Routing: legacy keyword planner (zero-overhead) অথবা semantic planner (LLM) —
  `planner_mode != legacy_keyword` হলে প্রতি request-এ LLM; shadow comparison চালু থাকলে
  **দুটোই** চলে (খরচ ×2)।
- Retrieval: MiniLM encode (lazy-load একবার ✓, কিন্তু **text→vector memoization নেই** —
  একই goal/context বারবার encode হয়) + lexical Jaccard blend (0.6 semantic weight) +
  cross-encoder reranker (ms-marco-MiniLM) প্রতি candidate-জোড়ায় — retrieval loop-এ সবচেয়ে
  ব্যয়বহুল ধাপ। Cosine similarity pure-Python loop।
- Decision cache: শুধু **anonymous deterministic** request-এর জন্য (tenant request কখনোই cache
  হয় না — সঠিক isolation, কিন্তু tenant পথ পুরোপুরি uncached); cache key-তে already
  task/semantic digest আছে, tenant-scoped key যোগ করলে tenant পথও cacheable হতো।
- Learning: `experience_mining` + `_learning_guidance_for_task` (verified experience টেনে আনে) +
  golden eval suite — runtime learning loop আছে।

### ১গ. Distill program (`infra/tiny-brain-distill/`)
- 302 seed traces (284 route + 18 dynamic_plan) 8টি manual knowledge corpus থেকে:
  `banglish_intent` (115 বাস্তব command), `coding_ops`, `infra_ops`, `security`, `repo_ops`,
  `pipeline`, `tool_use` (সবচেয়ে পাতলা — মাত্র 12 traces), `impact_analysis`।
- Grouped split (leakage-checked), SFT JSONL প্রস্তুত, HF Space আছে (`hf-tiny-brain-space`)।
- **Blocked: `review_status: pending_owner_review`** — `train_lora.py --run` exit 2 দিয়ে
  থামে যতক্ষণ owner approve না করেন। অর্থাৎ manual knowledge corpus তৈরি, কিন্তু এখনো
  কোনো adapter train হয়নি এই পথে।
- Feedback loop: `ingest_failure_trace.py` আছে, কিন্তু committed `failure_traces.jsonl`
  **খালি (0 rows)** — miner-এর প্রতিটি refresh-এ জমা brain-disagree trace (এখন 41) expose
  হয় artifacts-এ, distill-এ ঢোকে না।

## ২. গতি (Speed) — কোথায় সময় যায়, কী করা যায়

| # | বাধা | প্রমাণ | Fix | লাভ |
|---|---|---|---|---|
| S1 | Triage: panel LLM call (প্রতি PR ~3 voter × prompt) | brain compute 0.004–0.06 ms বনাম LLM সেকেন্ড-দশক | Panel-skip rate বাড়ানো — শর্ত: expanding-window clear-precision ≥0.90 (এখন 0.66) → shadow ডেটা জমা + calibration (v12/v13 হয়ে গেছে, সময়ই লাগবে) | **সবচেয়ে বড়** (প্রতি skip = পুরো panel বাঁচে) |
| S2 | Brain service: encode পুনরাবৃত্তি | `encode()`-এ cache নেই; retrieval-এ একই text বারবার | Exact-text LRU memo (bounded, e.g. 4096 entries) — isolation-safe (text deterministic) | retrieval latency −30–60% (candidate সংখ্যার উপর নির্ভর) |
| S3 | Reranker খরচ | cross-encoder প্রতি জোড়ায় | Lexical top-K (যেমন 12) -এর পরেই rerank; K এর বেশি candidate-এ lexical-ই যথেষ্ট | rerank cost সীমিত |
| S4 | Tenant decision cache নেই | শর্ত: tenant_id is None | Cache key-তে tenant_id যোগ করে tenant-scoped cache + TTL (digest key already আছে) | পুনরাবৃত্ত tenant task-এ planner LLM বাদ |
| S5 | Semantic planner shadow ×2 খরচ | `_build_planner_comparison` | shadow sampling rate (যেমন 5%) — telemetry যথেষ্ট, খরচ 1/20 | LLM খরচ −95% shadow-তে |
| S6 | First-hit cold start | lazy backend load প্রথম request-এ | Startup-এ eager warmup (lifespan) + HF Space keep-warm ইতিমধ্যে আছে | p99 spike দূর |
| S7 | `record_shadow()` sync POST | urllib timeout=10s review পথে | ThreadPool fire-and-forget (CI job-এ প্রভাব সামান্য) | worst-case stall দূর |

**সারাংশ:** triage মস্তিষ্ক নিজে ইতিমধ্যে "instant" — দ্রুততর করার অর্থ panel-skip-এর নিরাপদ হার
বাড়ানো (S1, ডেটা-নির্ভর) এবং service retrieval-এ memoization (S2–S5, কোড-লিখিত, এক PR-এ করা যায়)।

## ৩. বুদ্ধি (Intelligence) — manual knowledge injection-সহ

### বিদ্যমান manual-knowledge চ্যানেল (শক্তি অনুযায়ী)
1. **Hand rules (`predict` floors)** — secret/CI/revert-এর মতো নির্দিষ্ট জ্ঞান কোডে; তাৎক্ষণিক,
   পরীক্ষণযোগ্য। দুর্বলতা: scaling manual; NB artifact চালু হলে rules shadow-তে থাকে (baseline)।
2. **Knowledge corpora → SFT traces (distill)** — 8টি JSON corpus হাতে লেখা; schema-তে
   `verification_reference` দিয়ে প্রতিটি surface যাচাইযোগ্য। দুর্বলতা: **owner approval আটকে**
   (302 traces ready, train হয়নি); `tool_use` corpus পাতলা (12 traces)।
3. **Runtime experience writes** (`/v1/brain/experience`, consent-gated) — live ভুল থেকে শেখা
   সম্ভব; কিন্তু triage-এর miner traces এই চ্যানেলে আসে না (feed টা wire করা বাকি)।
4. **Semantic memory ingest** (`ingest_document_rag`, `store_document`) — runtime-এ নতুন
   ডকুমেন্ট/knowledge ঢুকিয়ে recall উন্নত করা যায়; brain service-এর retrieval এটা ব্যবহার করে।
5. **Golden suites** (brain service-এর golden eval + distill seed gate) — regression জ্ঞান;
   নতুন failure golden case হলে মস্তিষ্ক "ভুলতে" পারে না।

### ফাঁক ও প্রস্তাব (impact/effort ক্রমে)
| # | কাজ | কেন | Effort |
|---|---|---|---|
| I1 | **Miner failure traces → distill ingest auto-wire**: refresh workflow-এর শেষে `failure_traces.jsonl` (41+) → `ingest_failure_trace.py` দিয়ে distill-এ; corrected trace human/brain-escalation দিয়ে verified | feedback loop বন্ধ করা — প্রতিটি ভুল lesson হয়ে যাবে | কম (workflow step + schema ম্যাপ) |
| I2 | **Owner review approve → LoRA train → Stage-2 compare**: প্রস্তুত corpus দিয়ে প্রথম adapter; হুবহু existing gate (`evaluate_adapter` + golden) | manual knowledge আসলে মস্তিষ্কে ঢুকবে; এখন 0% deployed | কম (approval) + GPU সময় |
| I3 | **পাতলা corpus ঘন করা**: `tool_use` (12) ও `pipeline` (10) traces — বাস্তব incident/runbook থেকে হাতে trace যোগ | দুর্বলতম surfaces | কম-মাঝারি (লেখার কাজ) |
| I4 | **"Ops playbook" versioned knowledge pack**: প্রতি incident-pattern এক trace + verification_ref (যেমন gateway restart loop, Render slot mismatch) — repo-ops corpus-এর ধাঁচেই | manual injection-এর সবচেয়ে durable রূপ; PR review-এ diff হয় | মাঝারি (ক্রমাগত) |
| I5 | **Triage: author-history feature পুনঃবিবেচনা** — v4-এ বাদ দেওয়া হয়েছিল (MERGE-collapse); author_stats artifact ইতিমধ্যে আছে, CV দিয়ে প্রমাণ সাপেক্ষে feature হিসেবে ফেরত আনা যায় | expanding REVIEW=0-এর একমাত্র অচেষ্টিত feature-lever | মাঝারি (CV প্রমাণ জরুরি) |
| I6 | **Label decontamination-এর dividend**: v13 panel fix-এর পরের refresh গুলোতে REVIEW label পরিষ্কার হবে — expanding REVIEW recall trend-ই দেখবে উন্নতি হচ্ছে কিনা | ইতিমধ্যে শিপড, সময় লাগবে | 0 (পর্যবেক্ষণ) |
| I7 | Brain service: semantic planner cutover decision `_build_planner_comparison` telemetry দিয়ে (legacy বনাম semantic accuracy) — inference-ভিত্তিক নয়, মাপা ভিত্তিতে | কোন planner "স্মার্ট" তা প্রমাণসহ সিদ্ধান্ত | কম (ড্যাশবোর্ড/রিপোর্ট) |

## ৪. Roadmap

- **P0 (এই সপ্তাহ, কোড):** S2 encode memo + S3 rerank top-K cap + S5 shadow sampling — এক PR, latency −উল্লেখযোগ্য, আচরণ-ঝুঁকি শূন্য (exact-text cache, deterministic)।
- **P0 (approval):** I2 — owner `review_status=approved` → Colab LoRA train → Stage-2 compare gate।
- **P1 (wiring):** I1 failure-trace auto-ingest refresh workflow-এ; I3 পাতলা corpus ঘন করা।
- **P1 (চলমান):** S1 panel-skip track — shadow clear-precision ≥0.90 টানা এলে NB enable (v13 shadow report এখন সেটা মাপে)।
- **P2:** I5 author-feature CV বিচার; I7 planner cutover মাপা সিদ্ধান্ত; S4 tenant decision cache।

> সৎ সীমা: S2/S3-এর শতাংশ অনুমান retrieval candidate-সংখ্যার উপর নির্ভরশীল (production-এ
> instrument করা হয়নি) — P0 PR-এর আগে/পরে latency log দিয়ে যাচাই করা উচিত।
> Triage বুদ্ধির অগ্রগতি মূলত **ডেটা-ঘড়ির** উপর: প্রতি refresh-এ real rows বাড়ছে (138→172+),
> panel label v13 থেকে পরিষ্কার — expanding-window-ই হবে আসল স্কোরবোর্ড।
