#!/usr/bin/env bash
# next_claimable.sh — the priority-ordered claim queue for your lane.
# ============================================================================
# Claim order comes from ONE place — scripts/ci/claim_order.py, derived from the
# label SSOT (config/labels.yml → issue_label_policy.json) (#2049 step E):
#   GSPQ: P0 → group:step-2 (seq) → P1 → group:step-3 (seq) → P2 → rest, oldest first.
#   Missing priority label = lowest (unlabeled issues never jump the queue).
#   Claimed (status:claimed / status:in-progress), has-pr and type:ledger issues
#   are never offered — the old copy only knew the dead status:in-progress label.
#
# Usage:
#   ./scripts/agents/next_claimable.sh <lane> [limit]
#     lane:  planner | coder | ci | pr-helper | browser | platform
#     limit: max rows to show (default 10)
#
#   GH_TOKEN must be set (or use an authenticated gh CLI).
#
# Output: the lane's unclaimed issues in claim order + a ready-to-paste
#         atomic claim command for the top issue.
# ============================================================================
set -euo pipefail

LANE="${1:-}"
LIMIT="${2:-10}"

if [ -z "$LANE" ]; then
  echo "Usage: ./scripts/agents/next_claimable.sh <lane> [limit]" >&2
  echo "  lane: planner | coder | ci | pr-helper | browser | platform" >&2
  exit 1
fi

export GH_TOKEN="${GH_TOKEN:-$(gh auth token 2>/dev/null || true)}"

# Resolve the gh binary once (CI: /usr/bin/gh; some dev shells: ~/bin/gh).
GH_BIN="$(command -v gh || true)"
if [ -z "$GH_BIN" ] && [ -x "$HOME/bin/gh" ]; then GH_BIN="$HOME/bin/gh"; fi
if [ -z "$GH_BIN" ]; then
  echo "error: gh CLI not found (install github cli or put it on PATH)" >&2
  exit 1
fi
export GH_BIN

CLAIM_ORDER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../ci" && pwd)"
python3 - "$LANE" "$LIMIT" "$CLAIM_ORDER_DIR" <<'PY'
import json, os, subprocess, sys

lane, limit = sys.argv[1], int(sys.argv[2])
sys.path.insert(0, sys.argv[3])
from claim_order import ClaimPolicy, claim_queue  # noqa: E402 - SSOT claim order (#2049 E)

repo = os.environ.get("GH_REPO", "Supremeai-bd/supremeai")
policy = ClaimPolicy.load()

def gh_list(extra_labels):
    cmd = [os.environ.get("GH_BIN", "gh"), "issue", "list", "--repo", repo, "--state", "open",
           "--limit", "400", "--json", "number,title,labels,createdAt"]
    for lb in extra_labels:
        cmd += ["--label", lb]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"gh error: {r.stderr.strip()}", file=sys.stderr)
        sys.exit(1)
    return json.loads(r.stdout or "[]")

def labels_of(i):
    return [l["name"] for l in i["labels"]]

queue = claim_queue(gh_list([]), lane, policy)
rows = [(policy.rank(labels_of(i)), i["createdAt"], policy.priority(labels_of(i)), i,
         "lane" if f"handoff:{lane}" in labels_of(i) else "generic") for i in queue]

if not rows:
    print(f"No unclaimed issues for lane '{lane}'.")
    print("Never idle — check adjacent lanes' backlogs with the auditor before sitting silent.")
    sys.exit(0)

print(f"Next claimable for lane '{lane}' (claim order — scripts/ci/claim_order.py, label SSOT)\n")
print(f"  {'PRIORITY':<12} {'#':<6} {'CREATED':<11} {'POOL':<8} TITLE")
for rank, created, p, i, pool in rows[:limit]:
    marker = "  <-- CLAIM THIS" if i["number"] == rows[0][3]["number"] else ""
    print(f"  {p:<12} {i['number']:<6} {i['createdAt'][:10]:<11} {pool:<8} {i['title'][:64]}{marker}")

top = rows[0][3]
print(f"\nClaim the top issue:")
print(f"  GH_TOKEN=<token> GH_REPO={repo} ./scripts/ci/atomic_claim.sh {top['number']} <identity> --status-label status:claimed")
print("\nSkipping a priority level requires a stated reason on the skipped issue.")
PY