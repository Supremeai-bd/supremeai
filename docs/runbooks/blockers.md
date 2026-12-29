# Blockers — কার জন্য কী আটকে আছে

FounderOS-এর BLOCKERS.md প্যাটার্ন: প্রতি entry-তে কীসের জন্য অপেক্ষা করছে
নামসহ বলা থাকে, এবং কিছুই run থামিয়ে দেয় না।

| Since | Item(s) | Waiting on | Effect until cleared |
|---|---|---|---|
| 2026-12-29 | `MISTRAL_API_KEY` | Owner-এর Infisical-এ key যোগ করা | Brain-এর Mistral path degraded; shadow/model coverage অসম্পূর্ণ |
| 2026-12-29 | `production` branch reviewers | Owner-এর GitHub branch-protection সেটিংস | PR merge-gate-এ অপ্রয়োজনীয় human-review বাধা |
| 2026-12-29 | Guest-cleanup migration (`20261227121500_tower_no_guest_rows.sql`) repo-তে push | Push-এর সিদ্ধান্ত (ফাইলটি local clone-এ আছে) | Production-এ trigger + delete live, কিন্তু fresh deploy-এ migration অনুপস্থিত থাকলে guest trap ফিরতে পারে |
| 2026-12-29 | Refresh job #7 | Schedule/job সেটিং (সর্বশেষ run #6) | Dataset refresh থেমে থাকা |
| 2026-12-29 | Tower সিদ্ধান্ত C5–C8 (`policy_rules` 0 rows, profile grants 0, admin আলাদা, legacy→viewer) | Owner policy সিদ্ধান্ত | Role-scope hardening অর্ধেক অবস্থায় |
| 2026-12-29 (cleared) | Core #2923 PR-template `Refs #N` settlement | Cleared: issue এখন closed | Fixed-but-open issues-এর settlement পথ খোলা |

কোন integration কোন env var/file-এর উপর দাঁড়িয়ে আছে — `python3 ops/ci/connections_check.py [--json]` এক পেজে দেখায় (মান ছাপে না, শুধু উপস্থিতি)।
