# tiny-brain-security-lane — Security / Anti-Hacking Officer training lane

> `infra/tiny-brain-distill`-এর পাশাপাশি একটা sibling lane। Issue #4 ladder ধাপ ৪ (distill)-এর
> security-officer variant। Tiny Brain-কে security / anti-hacking officer হিসেবে ট্রেইন করে,
> আমাদের কোডবেসের রিয়েল সাবসিস্টেম + টুল ক্যাটালগের ওপর grounded।

## কী আছে

| ফাইল | কী |
|---|---|
| `tool_catalog_manifest.json` | ভেরিফাই-করা রিয়েল টুল নাম (step_id → real_name + domain/risk/source)। |
| `make_security_seed_traces.py` | F2-schema goal→plan traces জেনারেট করে (`traces_seed.jsonl`)। কিছুতে web-research steps থাকে ("both" mode)। |
| `verify_security_plans.py` | verification + auto-fix harness: সব step রিয়েল catalog-এ আছে কিনা চেক + L1 classifier accuracy রিপোর্ট। |
| `web_research_verifier.py` | requirement vs collected web data coverage ভেরিফায়ার (SSRF-safe)। |
| `tests/test_verify_security_plans.py` | pytest for the harness। |

## Pipeline (reuses the core distill tooling)

```bash
# 1) seed traces
python infra/tiny-brain-security-lane/make_security_seed_traces.py

# 2) build SFT dataset + split + review gate  (reuse core builder)
python infra/tiny-brain-distill/build_trace_dataset.py \
    --seed infra/tiny-brain-security-lane/traces_seed.jsonl \
    --out  infra/tiny-brain-security-lane

# 3) verify + auto-fix (stdlib; runs here)
python infra/tiny-brain-security-lane/verify_security_plans.py

# 4) (optional) verify web research fulfills a requirement
python infra/tiny-brain-security-lane/web_research_verifier.py \
    --requirement "block cloud metadata endpoints" \
    --sources '[{"url":"https://github.com/Supremeai-bd/supremeai","text":"we block 169.254.169.254 and localhost in production"}]'

# 5) GPU train (owner review gate — after review_status=approved)
python infra/tiny-brain-distill/train_lora.py \
    --dataset infra/tiny-brain-security-lane/problem_solving_sft.jsonl \
    --manifest infra/tiny-brain-security-lane/split_manifest.json \
    --review   infra/tiny-brain-security-lane/review_report.json \
    --run --model Qwen/Qwen2.5-0.5B-Instruct --out ./adapter_security_out
```

## নিয়ম
- `strategy.steps` = dot-free capability identifiers (manifest-এর `step_id`); dots নিষিদ্ধ (`build_trace_dataset._is_identifier`)।
- `consent_to_learn` সবসময় true; `verified` সবসময় false (F2 contract)।
- ট্রেইন রান শুধু propose করে; execution গেটওয়ে-তে (ladder rule)।
- Train lane key/budget আলাদা — serving quota drain করে না।

Refs: issue #4, PR #2643, `infra/tiny-brain-distill/`, `infra/hf-tiny-brain-space/`, `docs/TINY_BRAIN_SECURITY_OFFICER.md`.
