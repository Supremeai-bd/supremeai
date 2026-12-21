#!/usr/bin/env bash
# বাংলা মন্তব্য: PR Checks (Tier 1) ব্যর্থ হলে পরের commit-এ priority-retry
# স্টেজে আগে শুধু এই ফাস্ট গার্ড/সিনট্যাক্স রোস্টার চালানো হয়। ব্যর্থ হলে
# fail-fast-cancel পুরো workflow run বাতিল করে দেয়; পাস করলে বাকি জব চলে।
set -euo pipefail

python -m compileall -q gateway core browser scripts
python ops/ci/workflow_validity_guard.py --check
python ops/ci/run_all_guards.py --fast --early only --jobs 4
