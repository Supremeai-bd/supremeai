# PR CI battery — path-sharded (#2708 finding #2)

`config/ci/pr-battery.args` is the single source of truth for the PR battery:
it is read by `ci-pr.yml` (the `tests` job's battery step), by `make test`, and
by the stall/deadline budget contracts (`tests/ci/test_battery_stall_guard.py`,
`tests/ci/test_battery_deadline_budget.py`).

pytest argfiles do **not** support `#` comments, so the two header lines
(`-q`, `--timeout=90`) must stay first and the test paths are grouped below.
The grouping is by **path-shard**, so a CI run (or a local `make test`) sees
the same structure and the failure signal lands in the shard that owns it:

| Shard | Path prefix | Files | What it covers |
|-------|--------------|-------|----------------|
| apps/core/tests | `apps/core/tests/` | 24 | Core production paths: audit, auth, LLM router, middleware, brain eval, disaster recovery |
| apps/gateway/tests | `apps/gateway/tests/` | 13 | Gateway production paths: routing, paid/free avoidance, cascades, transport, brain adapter |
| apps/browser/tests | `apps/browser/tests/` | 13 | Browser production paths: foundation, pools, relay, hitl, canary, scraper |
| tests (ci guards) | `tests/` | 27 | Cross-cutting guards: deploy ledger, lifecycle, memory guard, router idempotency |
| infra/tiny-brain-distill/tests | `infra/tiny-brain-distill/tests/` | 3 | tiny-brain corpora + pipeline |

Total: 80 test paths (was 66 — expanded with 12 browser files and 2 gateway
files so the browser/gateway shards are proportionate instead of 1 file per
20-plus repo files).

## Why per-shard lines, not inline comments

`pytest -c <argsfile>` (which is how `@file` resolves) treats `#` as literal
text, so a `# core shard` line would be rejected as a missing file. The shard
identity is instead carried by (a) the path ordering in the args file (core →
gateway → browser → tests → infra, alphabetically within each shard) and
(b) this document.

## Running one shard locally

```sh
# e.g. the browser shard only
make test ARGS="$(grep -E '^apps/browser/tests/.*\.py$' config/ci/pr-battery.args | tr '\n' ' ')"
```

## Contracts (do not break)

- `make test` runs `@config/ci/pr-battery.args` — it must stay the same
  manifest (single source of truth; `tests/ci/test_pr_pipeline_efficiency.py`
  requires every listed path to exist and to not overlap the guards shard).
- Coverage: the PR battery runs with
  `--cov=apps/core --cov=apps/gateway --cov=apps/browser`, and
  `ops/ci/coverage_quality_gate.py --profile pr-lane` evaluates the
  `overall,critical,important,gateway,browser` tiers (floors in
  `ops/ci/coverage_policy.yaml`).
- The guards CI shard (`Critical Security & Architecture Guards Suite` in
  `ci-pr.yml`) must never contain the same file as the battery.
