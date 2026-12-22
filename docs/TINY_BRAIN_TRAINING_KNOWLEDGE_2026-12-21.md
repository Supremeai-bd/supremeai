# Tiny Brain — Training & Experience Knowledge (2026-12-21)

> বাংলা: আজকের (2026-12-21) Tiny Brain কাজের সঞ্চিত জ্ঞান — experience loop,
> security-intent training, code→image advisory ও distill gate। সব live
> প্রমাণসহ; পরবর্তী রক্ষণাবেক্ষণে এই ডকই এক-নজরের রেফারেন্স।
> Sources: #2596, #2598 (permanent additions), PRs #2513/#2639/#2641, idea #7, #4।

## 1. Experience loop (write → verify → recall) — LIVE & verified

**Env (Render `supremeai-tiny-brain` + Infisical `prod`):**

| Var | কাজ | শর্ত |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `BRAIN_EXPERIENCE_HASH_KEY` | store trio — যেকোনো একটা খালি হলে `/health` → `disabled_not_configured` | hash key ≥৩২ অক্ষর |
| `BRAIN_AUTH_TOKEN` | `/v1/brain/*` auth header | fail-closed in production |
| `BRAIN_EXPERIENCE_WRITE_TOKEN` | header `x-brain-experience-write-token` | experience write-এর জন্য আলাদা |
| `BRAIN_TRUSTED_VERIFIERS` | comma allowlist — `verified: true` write-এর জন্য | না থাকলে 403 |
| `BRAIN_EXPERIENCE_RETENTION_DAYS` | row expiry (default ১৮০) | 1–3650 |

**Write contract** (`POST /v1/brain/experience`): `consent_to_learn: true` বাধ্যতামূলক;
`verified: true` হলে `verified_by ∈ allowlist` + evidence sha256 না হলে 403/422।
`verified: false` → row `outcome=pending` → **recall-এ ব্যবহারযোগ্য নয়**।

**Recall contract** (`experience_store.recall`): row ছাড়তে হবে —
`agent_type=tiny_brain`, `task_type=problem_solving_experience`, `status=active`,
`outcome ∈ (success,failure)`, `policy_context.verification_status=verified`,
evidence non-empty, expiry পার হয়নি, tenant match, goal ≥২ term
(HMAC `BRAIN_EXPERIENCE_HASH_KEY`-এর সাথে digest + terms)। advisory_only ✓।

**Live proof (2026-12-21):** verified write `89dc3bb0-481f-48a5-9260-4b96d2802366`
→ `reusable: true`; recall round-trip → `learning_guidance.status=matched`,
`recommended_strategy=health_probe_then_summarize`, `strategy_selection.source=
verified_experience`। DB verify SQL:

```sql
SELECT count(*) FROM decision_metadata
WHERE agent_type='tiny_brain' AND task_type='problem_solving_experience'
  AND status='active' AND outcome IN ('success','failure')
  AND policy_context->>'verification_status'='verified'
  AND (expiry IS NULL OR expiry > now());
```

## 2. Security-intent training (corpus → NB classifier) — v2+ union

**Corpus:** `infra/hf-tiny-brain-space/security_intent_training.jsonl` —
**১১৩ row (৮৭ train / ২৬ validation)** = #2639 v2 (anti-hacking, CI secret-leak,
telemetry-gathering, tool-selection) ∪ #2641 multilingual (XSS/CSRF/authz, bn)।
Schema **strict**: `{"text","label","split"}` — ঠিক তিনটা key; `LABELS =
("security_related","other")`; **প্রতিটি label-এ train ও validation দুটোই থাকতে হবে**।

**রক্ষণাবেক্ষণ:**
1. Row যোগ করুন (EN + বাংলা + Banglish; negative `other` rowও দিন — শুধু
   security row বাড়ালে over-firing হবে)।
2. `MODEL_VERSION` bump করুন (`security-intent-charword-nb-vN`)।
3. Train: `TinySecurityIntentBrain.train_from_file()` (CPU, startup-এ)।
4. Gate: `model_only_validation_accuracy ≥ 0.9`,
   `guarded_route_validation_accuracy ≥ 0.95` (tests assert করে)।
5. Count assertion `tests/test_tiny_brain_service.py`-তে নতুন total-এ আপডেট।
6. নতুন vocabulary `_SECURITY_TOPIC_CUE`-তে যোগ করুন (guard override —
   model-এর ওপরে lexical safety guard-এর অগ্রাধিকার আছে)।

**Fail-closed invariants (কখনো ভাঙবেন না):** classify → `security_guidance` /
`direct_prompt` শুধু · `execution_allowed=False` · `tools_needed=[]` ·
production test-request → `deny_production` · staging → authorization বাধ্যতামূলক ·
সবসময় clarify-or-deny, **কোনো scanner/tool dispatch নয়** (repo policy:
`/v1/brain/security/assess` fail-closed)।

## 3. Code→image — knowledge কোথায়, advisory কীভাবে

> **Owner policy (2026-12-21):** image generation-এ **ফ্রি অপশন = first priority**,
> যেকোনো paid/HF image API থাকলেও। Router-এর zero-cost lane এখন **default ON**
> (`SUPREMEAI_VISUAL_GEN=0` দিয়ে opt-out/rollback)। paid `/v1/images/generations`
> (HF) শুধু explicit fallback/endpoint user-এর জন্য।

- **Knowledge (PR #2513, idea #7):** `skills/visual-generation/SKILL.md`
  (rules/procedure/triggers) + `apps/core/brain/visual_gen/` (primitives-এ ১৪টা
  SVG primitive + keyword tables = "শেখার মূল অংশ", director/render/scene_recipe)।
- **Wire (PR #2639):** isolated Docker image-এ `core` package নেই →
  `apps/core/services/brain/visual_advisory.py` = **flat parity-copy**
  (Dockerfile COPY করে); `/v1/brain/route` image intent-এ `visual_route`
  advisory (`advisory_only: true`) দেয় — dispatch/render কেবল platform
  `visual_gen`-এ ($0, paid API নয়)।
- **Drift guard:** parity test (১০ fixture EN+bn) + mirror-registry entry
  `in-repo/brain-visual-advisory` (sanctioned intentional clone; drift_check=false,
  proving = parity test) + flat-sibling allowlist `visual_advisory`
  (`manifest_parity_helpers`)। director-এর keyword table বদলালে parity test
  FAIL হবে — ইচ্ছাকৃত fail-closed signal।

## 4. Distill lane (Tier-2, #2596 E4 / idea #4) — gate semantics

`infra/tiny-brain-distill/`: `make_seed_traces.py → build_trace_dataset.py →
train_lora.py → evaluate_adapter.py` (Colab/GPU)। Gate =
**non-inferiority** (adapter ≥ base: score + json_valid); `verdict=better`
informational। Metrics = frozen golden plan-এর সাথে **plan-JSON agreement,
semantics নয়** (report-এ honest note থাকে)। প্রথম run (2026-12-21): base 0.00 →
adapter 0.179, `json_valid` 0→0.714 (format শেখা হয়েছে) কিন্তু `key_match`/
`steps_*` = 0 → **content শেখার জন্য data scale আগে, epoch/rank পরে**
(৪৮ example-তে score-chasing = overfit)। `decision_metadata`-র verified rows
ভবিষ্যতের trace feedstock।

## 5. Related guards/PRs (এই দিনের)

- `ops/ci/provider_key_operator_guard.py` (E1, #2596): operator surfaces-এ
  provider key নিষিদ্ধ (`.env.example` / boot-critical / fix-suggestions /
  specs `required_when`) — `run_all_guards`-এ wired।
- Merged: **#2639** (E1 + visual advisory + security v2) · #2641 (multilingual
  corpus) · #2513 (visual_gen) · #2642 (৬৪-trace distill dataset)।
- Open: **#2650** (security-officer L1 corpus + L2 distill + web verifier —
  এই corpus-এর উপরে বানাচ্ছে; overlap মিলিয়ে নেওয়া ভালো)।
