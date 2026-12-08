# MCP Tower: Python executable specs

These are **test oracles, not production code**. The real implementation is the TypeScript MCP Tower in `infrastructure/mcp-control-plane/`. Each file pins one contract (atomic claim, work-next, tool consolidation, claim quota, evidence envelope, nightly train), and the `tests/test_s0*_*.py` / `test_s12_nightly_train.py` suites run them offline.

They moved here from `scripts/tower/` in dead-code audit batch 10 (#892): nothing in production imports them, so the architecture guardian correctly reported them unreachable. `scripts/tower/work_queue_query_reference.py` stays in `scripts/tower/` because `scripts/ci/bridge_landing_watchdog.py` loads it at runtime.
