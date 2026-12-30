# MCP Tower: Python executable specs

These are **test oracles, not production code**. The real implementation is the TypeScript MCP Tower in `infra/mcp-control-plane/`. Each file pins one contract (atomic claim, work-next, tool consolidation, claim quota, evidence envelope, nightly train), and the `tests/test_s0*_*.py` / `test_s12_nightly_train.py` suites run them offline.

They moved here from `ops/tower/` in dead-code audit batch 10 (#892): nothing in production imports them, so the architecture guardian correctly reported them unreachable. The S05 queue reference implementation was later inlined into `tests/test_s05_unified_queue.py` (shrink Batch 2b): its only consumer was that suite, and the `bridge_landing_watchdog.py` runtime loader cited here previously no longer exists in the repo.
