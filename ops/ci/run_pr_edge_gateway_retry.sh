#!/usr/bin/env bash
# বাংলা মন্তব্য: PR Edge-Gateway TS Gate ব্যর্থ হলে পরের commit-এ priority-retry
# স্টেজে আগে শুধু এটিই চালানো হয়।
set -euo pipefail

cd edge-gateway
npm ci --ignore-scripts --no-audit --no-fund
npm run typecheck
npm run test:ci
