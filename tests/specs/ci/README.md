# CI pipeline: Python executable specs

**Test oracles, not production code.** Each file is a deterministic, offline reference implementation of one rule from `AUTONOMOUS_TRANSIT_PIPELINE.md`, and the tests named below exercise it:

| Spec | Rule | Tests |
|---|---|---|
| `self_healing_reporter.py` | Rules 16 + 26: dedup-guarded failure issues, 3-strike quarantine | `tests/test_self_healing_pipeline.py` |
| `stale_claim_releaser.py` | Rule 9: 30-minute stale-claim expiry | `tests/test_self_healing_pipeline.py`, `tests/test_claim_lease_ssot.py` |
| `staggered_rolling_train.py` | Federation transit Tier 4: staggered rolling train | `tests/test_federation_transit.py` |

They moved here from `scripts/ci/` in dead-code audit batch 12 (#892) because no workflow, hook or module runs them. The live counterparts are:
- `scripts/ci/claim_lease.py`: claims and leases (its own stage TTLs; the 30-min claim lease lives in `stale_claim_releaser.py`)
- `scripts/ci/hourly_satellite_batcher.py`: freshness SSOT, which `staggered_rolling_train` imports
- `scripts/agents/self_healing_reporter.py`: the operator CLI listed in `docs/runbooks/manual_tools.yml`

The repo-root paths inside these files use `parents[3]`.
