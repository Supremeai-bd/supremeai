# Tiny Brain — Security Officer Knowledge Corpus

> বাংলা: এই ডকুমেন্টটা আমাদের "tiny ai brain"-কে একটা **security / anti-hacking officer** হিসেবে
> ট্রেইন ও পরিচালনা করার জন্য একটা single source of truth। এটা **একাধিক উপায়ে** ইউজ হয়:
>
> 1. **RAG / runtime context** — ব্রেইন রানটাইমে প্রয়োজনীয় সিকিউরিটি কনটেক্সট হিসেবে।
> 2. **L1 CPU classifier corpus** — `infra/hf-tiny-brain-space/security_intent_training.jsonl` বিল্ড করার রেফারেন্স।
> 3. **L2 distill seed traces** — `infra/tiny-brain-security-lane/`-এর গোল/স্ট্র্যাটেজি স্টেপগুলো এই কর্পাস থেকে নেওয়া।
> 4. **Tool grounding** — কোন কোন রিয়েল টুল/সাবসিস্টেম ব্রেইন প্ল্যান করতে পারে তার ম্যাপ।
>
> Refs: issue #4 (training ladder), PR #2643 (Tiny Brain train lane), `infra/tiny-brain-distill/`, `infra/hf-tiny-brain-space/`.

---

## 1. আর্কিটেকচার: Tiny Brain = দুইটা লেয়ার

SupremeAI-এর Tiny Brain দুই স্তরের:

### L1 — CPU security-intent classifier (`infra/hf-tiny-brain-space/tiny_brain.py`)
- Generative LLM fine-tune **নয়**; versioned synthetic corpus থেকে CPU-তে multinomial Naive Bayes ট্রেইন করে।
- Corpus: `security_intent_training.jsonl` (সীমা: ≤512 KB, ≤2000 examples, text ≤500 chars)।
- লেবেল: `security_related` vs `other`; split: `train` / `validation`।
- Route করে ৩টা sub-intent:
  - `security_test_request` — active pentest/scan চাইছে। **production/live → deny**; staging → require verified authorization; ambiguous → clarify environment+scope। **কোনো tool dispatch করে না**।
  - `security_result_question` — incomplete/partial/failed/not_assessed আলাদা করে; "no confirmed exploit" মানে "safe" নয়।
  - `security_guidance` — শুধু defensive advice; কোনো live test নয়।
- গার্ড (lexical overrides): `_guarded_label` সবসময় security topic/active-test cue-কে `security_related` ফেরত দেয়; production cue → deny; deployment cue → `other`।
- **Execution capability: none** — এই ক্লাসিফায়ার শুধু রাউট করে, কোনো অনুমোদন বা টুল কল করে না।

### L2 — LLM distill / LoRA planner (`infra/tiny-brain-distill/`)
- Problem-solving traces (goal → plan) থেকে `Qwen/Qwen2.5-0.5B-Instruct` LoRA-তে SFT।
- Pipeline: `make_seed_traces.py` (golden suite → F2-schema traces) → `build_trace_dataset.py` (validate + grouped split + review gate) → `train_lora.py --run` (review-gated, Colab/Kaggle free GPU)।
- **একটা student শুধু plan propose করে**; execution authority গেটওয়ে-তে থাকে (ladder rule)।
- **Train lane** (`apps/core/llm/llm_gateway/train_lane.py`): train কল আলাদা key (`SUPREMEAI_TRAIN_PROVIDER_KEY_*`) + আলাদা budget — serving quota কখনো drain করে না।

### MCP tools (Tower catalog over which the brain plans)
`infra/mcp-control-plane/src/tools/tiny_brain.tools.ts`:
- `tiny_brain.route` — bounded task plan (≤3 steps) তৈরি করে; execution গেটওয়ে-তে। `discoverForPrompt` ক্যাটালগ থেকে প্রম্পট-সম্পর্কিত ক্যাপাবিলিটি খুঁজে আনে (≤12)।
- `tiny_brain.execute_step` — শুধু পরবর্তী **read-only** step চালায়; approval-required/non-read step বাইরের approval-এর জন্য থেমে যায়।
- `tiny_brain.verify_outcome` — criterion-level রেজাল্ট allowlisted verifier-এ জমা দেয় (evidence hash লাগে)।
- `tiny_brain.experience` — bounded experience (goal, strategy, outcome, consent_to_learn) ব্রেইনে রেকর্ড করে (শেখার ডেটা; execution নয়)।

প্ল্যান কনট্রাক্ট ভ্যালিডেশন (`hasValidatedPlanContracts`): step_id `step-[1-3]`, ক্যাপাবিলিটি ক্যাটালগে থাকতে হবে, input binding-এর type match হতে হবে, dependency cycle থাকতে পারবে না।

---

## 2. রিয়েল সিকিউরিটি সাবসিস্টেম (কী কাজ করে)

এগুলো **অ্যাকচুয়ালি ইমপ্লিমেন্টেড**। অফিসার এদের ওপর প্ল্যান করতে পারে।

| সাবসিস্টেম | ফাইল | কী করে |
|---|---|---|
| AutonoGuard Engine (Master governance) | `apps/core/autonoguard_engine.py` (480 ln) | JIT OTP সেনসিটিভ অপারেশনে (`SENSITIVE_OPS`: `/api/v1/admin/`, `/billing/`, `/payments/`, `/tenant-admin/`, `/evolution/`, `/tools/ops/`, `/orchestrate/`, `/skills/execute`, `/system/`, `/api/sensitive/`)। AST scan কোড এক্সিকিউশনের আগে। Self-heal loop। IP churn detection। `ANTI_HACKING_ENABLED = settings.enforce_anti_hacking`। |
| Sentinel Agent | `apps/core/agents/runtime/sentinel_agent.py` (310 ln) | ব্যাকগ্রাউন্ড health monitor। `_validate_endpoint_url` SSRF guard: metadata IPs (169.254.169.*, 10.*, 172.16-31.*) ব্লক, prod/staging-এ localhost ব্লক (শুধু 8080 অলাও)। |
| Secret policy | `apps/core/secret_policy.py` | `JWT_SECRET_MIN_LENGTH = 64`; canonical env `SUPREMEAI_JWT_SECRET` (`JWT_SECRET` deprecated alias)। |
| Web Learning Policy (SSOT) | `apps/core/web_learning_policy.py` | URL fetch allow/block। Default allow: docs.python.org, developer.mozilla.org, github.com, raw.githubusercontent.com, api.github.com। Block: 169.254.169.254, metadata.google.internal, 127.0.0.1, localhost, 0.0.0.0। `WEB_LEARNING_STRICT=true` → unknown deny (fail-closed)। |
| Brain security policy | `apps/core/services/brain/security_policy.py` | Fail-closed decision policy; `evaluate_security_assessment` — কোনো scanner/network নেই, শুধু policy decision। |
| AST security scanner | `core/security/ast_security_scanner.py` (canonical) | `ImmuneSystemScanner`, `ASTSecurityScanner`, `ASTSecurityScannerEngine`, `SecuritySandboxError` — autonoguard এটা ইম্পোর্ট করে। |
| IP blocklist manager | `core/security/ip_blocklist_manager.py` (canonical) | IP blocklist SSOT। |
| Policy modules | `core/policy/action_policy.py`, `core/policy/effective_policy.py`, `core/agents/runtime/agent_tool_policy.py` | canonical policy engines। |

### ইম্পোর্ট shim (স্টাব নয়!)
নিচের ফাইলগুলো ৬-১৩ লাইনের মনে হয় কিন্তু **স্টাব নয়** — এগুলো পুরনো import path-এর জন্য re-export shim:
`apps/core/ast_security_scanner.py`, `apps/core/immune_system.py`, `apps/core/ip_blocklist_manager.py`,
`apps/core/action_policy.py`, `apps/core/agent_tool_policy.py`, `apps/core/effective_policy.py`।
সবাই canonical `core.security.*` / `core.policy.*` থেকে রি-এক্সপোর্ট করে। অফিসার এদের "missing" ভাববে না।

---

## 3. টুল ক্যাটালগ সারফেস (অফিসার কী প্ল্যান করতে পারে)

রিয়েল, ভেরিফাই করা ক্যাপাবিলিটি নাম (L2 স্টেপ আইডেন্টিফায়ার → রিয়েল টুল):
- Observability/health: `recent_error_logs`, `ci_gate`, `ci_evidence`, `release_integrity`, `schema_parity`, `service_health`, `dependency_health`, `provider_health`, `runtime_metadata`
- Memory/RAG: `recall_memories`, `search_semantic`, `ingest_document_rag`, `store_document`, `search_learned_facts`, `get_recent_episodes`, `record_task`
- System: `system_parity_audit`, `system_secret_inventory` (→ `system_secret_names_inventory`)
- MCP client: `mcp_discover` (→ `client.discover_mcp_server`), `mcp_list` (→ `client.list_mcp_servers`), `mcp_register` (→ `client.register_mcp_server`), `remote_call` (→ `remote.call`)
- Tiny brain: `tiny_brain_route`, `tiny_brain_exec`, `tiny_brain_verify`, `tiny_brain_experience`, `tiny_brain_top`
- Web / internet data: `web_search`, `open_url`, `search_web`, `web_ai` (গেটওয়ে টুল `apps/gateway/service/chat_tool_loop.py` এ ডেফাইনড)

ম্যানিফেস্ট: `infra/tiny-brain-security-lane/tool_catalog_manifest.json`।

---

## 4. Anti-hacking posture & threat model

- **Authorization**: AutonoGuard JIT OTP sensitive routes-এ; RBAC + capability gate (MCP `tool-access-policy`)।
- **SSRF**: Sentinel `_validate_endpoint_url` + Web Learning Policy blocklist (metadata IPs, localhost)।
- **Secret hygiene**: 64-byte JWT floor; canonical env name; Supabase service-role fallback only if ≥64 bytes।
- **Fail-closed**: Web Learning Policy strict mode deny-unknown; Brain security policy never dispatches scans; L2 student propose-only।
- **Quota isolation**: train lane never drains serving budget।
- **Known gaps (real, track separately)**: Python mirror blind to `tool_access_policy` (B2), Python mirror covers 63/178 tools (A4), CVE/dependency feed not auto-ingested (C3)। এগুলো অফিসারের ওয়েব-রিসার্চ লুপ দিয়ে monitor করা যায়।

---

## 5. Internet data collection → requirement fulfillment ("both" mode)

অফিসার দুইভাবে ইন্টারনেট ডেটা ইউজ করে:
1. **Planner proposes web-research steps** — L2 ট্রেসে `web_search` / `open_url` step থাকে; গেটওয়ে execution-এ চালায় (SSRF-safe via Web Learning Policy)।
2. **Web-research verifier** — `infra/tiny-brain-security-lane/web_research_verifier.py`: দেওয়া requirement + collected sources (url, text) নিয়ে চেক করে coverage (requirement keywords present? sources allowlisted? evidence sufficient?) → structured fulfill-check।

ওয়েব সোর্স অলাও করা হয় শুধু Web Learning Policy allowlist-এ (docs.python.org, github.com, raw.githubusercontent.com, api.github.com) — CVE/research-এর জন্য github raw/repo সবচেয়ে নিরাপদ। External unknown domain strict mode-এ ব্লক।

---

## 6. Plan → Execute → Verify → Experience loop

```
user goal
  → tiny_brain.route  (discover capabilities, build ≤3-step plan, validate contract)
  → tiny_brain.execute_step  (next READ-ONLY step only; approval-required stops)
  → tiny_brain.verify_outcome  (criterion results + evidence hashes)
  → tiny_brain.experience  (record bounded experience, consent_to_learn=true)
```
Verification & fix: `infra/tiny-brain-security-lane/verify_security_plans.py` ভ্যালিডেট করে যে সব স্টেপ রিয়েল ক্যাটালগে আছে; না থাকলে auto-fix (nearest-match remap বা drop) করে।

---

## 7. Training & verification runbook

```bash
# L1 (CPU, এখানেই চলে) — corpus expand করে verify:
python infra/hf-tiny-brain-space/tiny_brain.py        # prints model_status + accuracy

# L2 security officer lane
python infra/tiny-brain-security-lane/make_security_seed_traces.py
python infra/tiny-brain-distill/build_trace_dataset.py \
    --seed infra/tiny-brain-security-lane/traces_seed.jsonl \
    --out  infra/tiny-brain-security-lane
python infra/tiny-brain-security-lane/verify_security_plans.py
# GPU train (owner review-এর পর):
python infra/tiny-brain-distill/train_lora.py \
    --dataset infra/tiny-brain-security-lane/problem_solving_sft.jsonl \
    --manifest infra/tiny-brain-security-lane/split_manifest.json \
    --review   infra/tiny-brain-security-lane/review_report.json \
    --run --model Qwen/Qwen2.5-0.5B-Instruct --out ./adapter_security_out
```

> Honesty note: L2 LoRA রান এই sandbox-এ চলবে না (GPU + owner review gate)। ডেটাসেট + harness এখানেই ভ্যালিডেট করা যায়; actual training owner করবে।
