# Core domain relocation batch (#2297)

This branch groups three existing implementations into their relevant domains:

- `core.failure_fingerprint` → `core.errors.fingerprint`;
- `core.exceptions` → `core.errors.domain_exceptions`;
- `core.request_context` → `core.monitoring.http_request_context`.

The original modules remain as compatibility facades. Known production callers of failure fingerprint and request context use the new paths. Both request-context paths export the same ContextVar and middleware class, preventing split request state. Exception classes and the historic `SupremeAIError` alias are the same objects across both paths. A legacy pickle global reference to `core.exceptions.AuthenticationError` was checked. New serialized class references use the new module name; downstream code that introspects `__module__`, monkeypatches private globals on a facade, or unpickles in an older deployment still needs review. There is no automatic removal of the old imports.

## Evidence and limits

`PYTHONPATH=/home/user/domain-test-deps:$PWD python -m pytest --noconftest -q -o filterwarnings= tests/ops/test_core_domain_relocations.py tests/ops/test_failure_fingerprint_relocation.py core/tests/core/test_core_exceptions.py`: 20 passed, 6 warnings. This uses separately installed FastAPI 0.165.0 and httpx 0.28.1 with dependencies resolved at test time (including pydantic 2.14.4, not the lockfile's 2.14.3); it is not full locked-environment CI. Request ID propagation was tested through a real FastAPI TestClient.

`python scripts/ci/module_layout_guard.py --check`: passed after regenerating its map/baseline; flat count 138, duplicate-basename count 108, sys.path mutations 148 — no ratchet increase. The root modules remain as shims, so the root flat-file count has not decreased. Full application boot, real container builds, concurrent rollout/serialization compatibility and full Core tests are still outstanding.

Rollback the entire branch (new domain modules, facades, caller changes, generated map/baseline and tests) together. No database schema, deployment configuration or production gate is changed.
