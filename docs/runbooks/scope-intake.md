# Scope Intake — Tower/agent task শুরুর আগে লিখিত scope (B3)

> কেন: কী target-এ কাজ হবে, কোন branch-এ লেখা যাবে, কোন credential ব্যবহার
> হবে, কখন থামতে হবে — কাজ শুরুর আগেই লিখিত থাকলে scope-creep আর
> ভুল-credential probe ফাইল হওয়ার আগেই আটকায়, audit trail পরিষ্কার থাকে।
> Tower role-scopes (#2919) role স্তরের অনুমতি; এটা task স্তরের scope —
> দুটো একসঙ্গে ব্যবহার হয়।

## Workflow

1. **Task শুরুতে scope তৈরি** (dry-run template দেখে, তারপর লিখুন):

   ```bash
   python3 ops/ci/scope_intake.py init --task "fix webhook retry" \
     --target "ops/ci/webhook*" --target "tests/ci/test_webhook*" \
     --branch "feature/**" --credential SUPABASE_URL \
     --agent-id arena-2 --out scope.json --write
   ```

2. **Push/sweep-এর আগে check** (ফাইল + branch scope-এর ভেতরে আছে কিনা):

   ```bash
   python3 ops/ci/scope_intake.py check --scope scope.json \
     --files ops/ci/webhook_retry.py tests/ci/test_webhook_retry.py \
     --branch feature/webhook-retry
   # exit 1 + VIOLATION লাইন যদি কোনো ফাইল/branch বাইরে পড়ে
   ```

  changed-files তালিকা git থেকে: `git diff --name-only origin/main...HEAD` আউটপুট `--files-from` ফাইলে দিন।

3. **Stop condition** মানুন: scope-এর `stop_conditions` ভঙ্গ হলে (যেমন
   target-এর বাইরে ফাইল লাগছে) কাজ থামিয়ে scope আপডেট করে নতুন অনুমতি নিন —
   নীরবে scope বাড়ানো নয়।

4. **মেয়াদ**: দীর্ঘ task-এ `expires_at` (UTC ISO) দিন; মেয়াদ শেষ scope
   `validate`/`check`-এ violation হিসেবে ধরা পড়ে।

## নিয়ম

- Credential সবসময় **নামমাত্র** (`SUPABASE_URL`) — value scope ফাইলে কখনো নয় (`validate` নামের pattern মিলিয়ে দেখে)
- Target glob গুলো যতটা সম্ভব সরু রাখুন (`ops/ci/webhook*`, পুরো repo নয়)
- Branch glob Tower-এর অনুমোদিত namespace-এর সঙ্গে মিলিয়ে (`feature/**`, `agent/**`, `bridge/**`, `fix/**`, `docs/**`)
- Agent-দের জন্য সব mode-এ `--json` (stdout pure JSON)

Tower push flow-এ ভবিষ্যতের integration: pusher script push-এর আগে
`scope_intake.py check` চালাতে পারে (এখন manual ধাপ; slice push-এর
blob MATCH যাচাইয়ের পাশাপাশি)।
