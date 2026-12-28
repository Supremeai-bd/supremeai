# Session State — multi-step ops-এর resume-able JSON state (C6 হালকা সংস্করণ)

> কেন: deploy-window coalescing, ledger reconcile, Tower multi-step
> task-এর মতো কাজ মাঝপথে থামলে (agent context শেষ, runner crash) কোথায়
> ছিল বোঝা যায় না। এই pattern ধাপগুলোর অবস্থা ছোট JSON ফাইলে রাখে —
> নতুন process/agent `resume` দিয়ে বাকি ধাপ দেখে সেখান থেকে শুরু করে।
> ভারী REPL framework নয়: শুধু stdlib JSON + atomic write।

## Usage

```bash
# নতুন session (overwrite কখনো হয় না — --force ছাড়া)
python3 ops/ci/session_state.py init --file /tmp/deploy-session.json \
  --task "deploy window 42" --steps "snapshot,build,verify,promote"

# ধাপ শেষ হলে (evidence-সহ)
python3 ops/ci/session_state.py done --file /tmp/deploy-session.json verify \
  --evidence "run 123456789 green"

# মাঝপথে থামলে নতুন agent জিজ্ঞেস করে কী বাকি
python3 ops/ci/session_state.py resume --file /tmp/deploy-session.json
# → pending: promote

# সারাংশ (agent-দের জন্য --json)
python3 ops/ci/session_state.py --json status --file /tmp/deploy-session.json
```

## নিয়ম

- **Atomic write**: temp ফাইলে লিখে `os.replace` — অর্ধেক-লেখা state কখনো থাকে না
- **Corrupt/missing state = exit 2**: চুপচাপ নতুন করে শুরু নয় (ভুল জায়গা থেকে resume বিপজ্জনক)
- **Evidence বাধ্যতামূলক ভদ্রতা**: `done` ধাপে evidence লিখুন (run id, log, commit) — B2 evidence rule-এর ধারাবাহিকতা
- State ফাইল repo-র বাইরে রাখুন (runs-এর workspace/tmp); commit করবেন না

## কোথায় লাগবে (integration পরিকল্পনা)

- Deploy-window coalescing: window খোলা/বন্ধ ধাপগুলো session-এ
- Ledger reconcile: per-account ধাপের অগ্রগতি (বড় reconcile মাঝপথে থেমে resume)
- Tower agent multi-step task: agent বদলালেও state থেকে ধারাবাহিকতা

Python থেকে ব্যবহার: `ops/ci/session_state.py`-এর `new_state` /
`mark_step` / `pending_steps` / `save_state` import করুন (importlib path-load)।
