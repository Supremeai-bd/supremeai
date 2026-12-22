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

## Free-GPU Colab run (browser sign-in — no extra browser automation needed)

Kaggle GPU needs phone/ID verification (pre-tier gate), so Colab is the free-GPU path.
The login must be done by you (your own Google account) in your own browser — there is
no browser-automation tool here, and you should not log in from a bot.

**Easiest (recommended):** keep the browser tab open during training.

1. Open `colab_train_security_lane.ipynb` (this dir) in Colab with your own account
   (one-time browser sign-in).
2. **Runtime → Change runtime type → GPU (T4)**.
3. Run the cells. The notebook mounts GDrive (so the adapter survives Colab's ephemeral
   `/content`), clones the training branch, installs deps (it does **not** reinstall
   Colab's CUDA `torch`), flips `review_status` to `approved` in your local copy, and
   trains to GDrive.
4. **Keep the tab open until you see `adapter saved -> ...`** — the easiest, most
   reliable way to watch free-Colab's progress. (Alternative: enable background
   execution and close the tab; the runtime keeps training, but the tab-open path is the
   simplest to verify.)
5. Limits: free Colab caps a session ~12h and may idle-disconnect ~90 min; GDrive mount
   keeps the adapter. Push to Hugging Face via the optional cell if you want it off-Colab.

> Why not reinstall torch: Colab already ships a CUDA-enabled torch; `pip install torch`
> would clobber the GPU build. The notebook installs only `transformers peft trl
> accelerate datasets`.

## নিয়ম
- `strategy.steps` = dot-free capability identifiers (manifest-এর `step_id`); dots নিষিদ্ধ (`build_trace_dataset._is_identifier`)।
- `consent_to_learn` সবসময় true; `verified` সবসময় false (F2 contract)।
- ট্রেইন রান শুধু propose করে; execution গেটওয়ে-তে (ladder rule)।
- Train lane key/budget আলাদা — serving quota drain করে না।

Refs: issue #4, PR #2643, `infra/tiny-brain-distill/`, `infra/hf-tiny-brain-space/`, `docs/TINY_BRAIN_SECURITY_OFFICER.md`.

## One-command Colab launcher

`run_colab.sh` (this dir) detects the repo, prints the exact Colab URL for this
training branch, opens it in your browser (your own account), and prints the short
checklist. It deliberately does **not** log into Google — free Colab needs one
interactive sign-in per session, and nothing from the run changes your repo.

```bash
bash infra/tiny-brain-security-lane/run_colab.sh
```
